"""人审 / 回退领域服务（C2）。

只依赖：
- `gov_harness` 的公开对象：`Subject` / `Clock` / `IdGen` / `TrajectoryWriter` /
  `content_digest` / `text_digest` / `TrajectoryRecord`；
- 本包的 `state` / `store` / `audit`。

不依赖 FastAPI、不依赖场景生成逻辑；API 与 ScenarioService 在 C3/C5 调用本服务。
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy.exc import IntegrityError

from gov_harness.models import (
    Clearance,
    Clock,
    IdGen,
    Protocol_,
    Subject,
    TrajectoryRecord,
    Verdict,
    content_digest,
    text_digest,
)
from gov_harness.trajectory import TrajectoryWriter

from .audit import ReviewAudit
from .state import (
    DEFAULT_SLA_HOURS,
    REASON_CODES,
    GateBlocked,
    IllegalTransition,
    ReasonCodeInvalid,
    ReviewAction,
    ReviewForbidden,
    ReviewNotFound,
    ReviewState,
    SelfReviewDenied,
    StateConflict,
    allowed_actions,
    next_state,
    validate_reason,
)
from .store import ReviewRow, ReviewStore, ReviewTaskRow, RevisionRow

#: 具备审批资格的角色（起草人角色本身不能审批）
REVIEWER_ROLES = frozenset({"reviewer", "admin"})

#: 人审策略版本（写进轨迹的 prompt_fingerprint，便于复现）
REVIEW_POLICY_VERSION = "review-policy/v1"


class ReviewService:
    def __init__(
        self,
        *,
        store: ReviewStore,
        audit: ReviewAudit,
        trajectory: TrajectoryWriter,
        clock: Clock,
        ids: IdGen,
        sla_hours: float = DEFAULT_SLA_HOURS,
        policy_fingerprint: str = "sha256:unknown",
        review_policy_fingerprint: str | None = None,
    ) -> None:
        self._store = store
        self._audit = audit
        self._trajectory = trajectory
        self._clock = clock
        self._ids = ids
        self._sla = float(sla_hours)
        if not (0 < self._sla <= 720):
            raise ValueError(f"sla_hours must be in (0, 720], got {sla_hours!r}")
        self._policy_fp = policy_fingerprint
        self._review_fp = review_policy_fingerprint or content_digest(
            {"review_policy": REVIEW_POLICY_VERSION, "reason_codes": list(REASON_CODES)}
        )
        self._lock = threading.RLock()

    @classmethod
    def from_runtime(
        cls,
        rt: Any,
        *,
        sla_hours: float | None = None,
        db_path: str | os.PathLike[str] | None = None,
        audit_path: str | os.PathLike[str] | None = None,
        clock: Clock | None = None,
        ids: IdGen | None = None,
        review_policy_fingerprint: str | None = None,
    ) -> "ReviewService":
        """按 `build_runtime()` 的运行时装配（测试与 API 共用）。"""
        resolved_clock = clock or rt.clock
        resolved_ids = ids or rt.ids
        raw_sla: Any = sla_hours
        if raw_sla is None:
            raw_sla = os.environ.get("GOV_REVIEW_SLA_HOURS")
        resolved_sla = DEFAULT_SLA_HOURS if raw_sla in (None, "") else float(raw_sla)
        store = ReviewStore(db_path or (rt.root / "review.db"))
        audit = ReviewAudit(audit_path or (rt.root / "review_audit.jsonl"), resolved_clock)
        return cls(
            store=store,
            audit=audit,
            trajectory=rt.trajectory,
            clock=resolved_clock,
            ids=resolved_ids,
            sla_hours=resolved_sla,
            policy_fingerprint=rt.policy.fingerprint,
            review_policy_fingerprint=review_policy_fingerprint,
        )

    def close(self) -> None:
        self._store.close()

    # ------------------------------------------------------------------
    # 小工具
    # ------------------------------------------------------------------
    def _now(self) -> datetime:
        return self._clock.now()

    def _now_iso(self) -> str:
        return self._now().isoformat()

    @staticmethod
    def _json(obj: Any) -> str:
        return json.dumps(obj, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def _loads(raw: str | None, default: Any) -> Any:
        if raw is None or raw == "":
            return default
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return default

    @staticmethod
    def _roles(actor: Subject) -> str:
        return ",".join(sorted(str(r) for r in actor.roles))

    def _audit_append(self, kind: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            return self._audit.append(kind, **fields)

    def _traj(
        self,
        kind: str,
        tool: str,
        row: ReviewTaskRow,
        actor: Subject,
        *,
        args: Any,
        result: Any,
        review: dict[str, Any] | None = None,
        model_id: str = "human",
    ) -> dict[str, Any]:
        with self._lock:
            existing = self._trajectory.read_all(task_id=row.id)
            step = 1000 + sum(
                1 for r in existing if r.get("kind") in ("review", "revision")
            )
            record = TrajectoryRecord(
                task_id=row.id,
                session_id=row.session_id or f"sess-{row.id}",
                step=step,
                tool=tool,
                protocol=Protocol_.BUILTIN,
                args_digest=content_digest(args),
                result_digest=content_digest(result) if result is not None else None,
                verdict=Verdict.ALLOW,
                approval_id=None,
                latency_ms=0,
                tokens=0,
                dedup_hit=False,
                error_kind=None,
                model_id=model_id,
                prompt_fingerprint=self._review_fp,
                policy_fingerprint=self._policy_fp,
                traj_id=self._ids.new("traj"),
                kind=kind,
                clearance=actor.clearance,
                tenant_id=actor.tenant_id,
                trace_id=row.trace_id or None,
                review=review,
            )
            return self._trajectory.append(record)

    def _system_actor(self, row: ReviewTaskRow) -> Subject:
        return Subject(
            user_id="system",
            tenant_id=row.tenant_id,
            roles=frozenset({"system"}),
            clearance=Clearance.INTERNAL,
        )

    def _load_task(self, task_id: str, actor: Subject) -> ReviewTaskRow:
        row = self._store.get_task(task_id)
        if row is None or row.tenant_id != actor.tenant_id:
            raise ReviewNotFound(f"task not found: {task_id}")
        if row.created_by != actor.user_id and not (actor.roles & REVIEWER_ROLES):
            raise ReviewForbidden(f"task not visible to {actor.user_id}: {task_id}")
        return row

    @staticmethod
    def _require_creator(row: ReviewTaskRow, actor: Subject) -> None:
        if row.created_by != actor.user_id:
            raise ReviewForbidden(
                f"only the creator can act on {row.id} (creator={row.created_by})"
            )

    @staticmethod
    def _require_reviewer(actor: Subject) -> None:
        if not (actor.roles & REVIEWER_ROLES):
            raise ReviewForbidden(
                f"reviewer/admin role required, got roles={sorted(actor.roles)}"
            )

    def _transition(
        self, row: ReviewTaskRow, action: ReviewAction, actor: Subject
    ) -> ReviewState:
        try:
            return next_state(ReviewState(row.state), action)
        except IllegalTransition:
            self._audit_append(
                "review.invalid_transition",
                task_id=row.id,
                action=action.value,
                state=row.state,
                actor_id=actor.user_id,
                revision=row.current_revision,
            )
            raise

    def _invalid(self, row: ReviewTaskRow, action: ReviewAction, actor: Subject) -> None:
        self._audit_append(
            "review.invalid_transition",
            task_id=row.id,
            action=action.value,
            state=row.state,
            actor_id=actor.user_id,
            revision=row.current_revision,
        )
        raise IllegalTransition(
            ReviewState(row.state), action, allowed_actions(ReviewState(row.state))
        )

    # ------------------------------------------------------------------
    # 创建 / 版本
    # ------------------------------------------------------------------
    def create_task(
        self,
        *,
        task_id: str,
        scenario_key: str,
        scenario: str,
        title: str,
        input_data: Any,
        actor: Subject,
        trace_id: str = "",
        session_id: str = "",
        sla_hours: float | None = None,
        prompt_version: str = "",
        prompt_fingerprint: str = "",
        policy_fingerprint: str = "",
    ) -> dict[str, Any]:
        if not task_id:
            raise ValueError("task_id must not be empty")
        sla = self._sla if sla_hours is None else float(sla_hours)
        if not (0 < sla <= 720):
            raise ValueError(f"sla_hours must be in (0, 720], got {sla_hours!r}")
        now = self._now_iso()
        self._store.insert_task(
            id=task_id,
            tenant_id=actor.tenant_id,
            scenario_key=scenario_key,
            scenario=scenario,
            title=title or "",
            state=ReviewState.DRAFT.value,
            current_revision=0,
            final_revision=None,
            final_artifact_path=None,
            final_artifact_digest=None,
            created_by=actor.user_id,
            created_role=self._roles(actor),
            trace_id=trace_id,
            session_id=session_id,
            input_json=self._json(input_data),
            sla_hours=sla,
            due_at=None,
            submitted_at=None,
            validation_json=None,
            prompt_version=prompt_version or "",
            prompt_fingerprint=prompt_fingerprint or "",
            policy_fingerprint=policy_fingerprint or self._policy_fp,
            created_at=now,
            updated_at=now,
        )
        return self.get_task(task_id, actor)

    def add_revision(
        self,
        task_id: str,
        *,
        content: str,
        actor: Subject,
        output: Any = None,
        validation: Any = None,
        artifact: dict[str, Any] | None = None,
        source: str = "generated",
        parent_revision: int | None = None,
        restored_from: int | None = None,
        new_input: dict | None = None,
        request_id: str | None = None,
        prompt_version: str | None = None,
        prompt_fingerprint: str | None = None,
    ) -> dict[str, Any]:
        """新增一个 revision（生成/修订/手工/回退）。

        - `source="restored"`：`parent_revision` 是**被回退到的目标版**，
          `restored_from` 是**被放弃的原 head**；审计发 `revision.restored`；
        - 其余来源：`parent_revision` 必须是当前 head（首版为 None）；
          审计发 `revision.created`；
        - `rejected`/`final` 下新增 revision 会回到 `draft`（final 为新周期）。
        """
        self.sweep_expired()
        row = self._load_task(task_id, actor)
        self._require_creator(row, actor)
        state = ReviewState(row.state)
        if state in (ReviewState.PENDING_REVIEW, ReviewState.APPROVED, ReviewState.EXPIRED):
            self._invalid(row, ReviewAction.REVISE, actor)
        if source not in ("generated", "revised", "manual", "restored"):
            raise ValueError(f"unknown revision source: {source!r}")
        if state is ReviewState.FINAL and source == "restored":
            self._invalid(row, ReviewAction.RESTORE, actor)
        if not isinstance(content, str) or not content.strip():
            raise ValueError("content must be a non-empty string")
        head = self._store.head_revision(task_id)
        head_rev = head.revision if head else 0
        rev = head_rev + 1
        if source == "restored":
            if parent_revision is None:
                raise ValueError("restore requires parent_revision (the target revision)")
            parent = int(parent_revision)
            if parent < 1 or parent >= rev:
                raise ValueError(f"restore target must be an earlier revision, got {parent}")
            target = self._store.get_revision(task_id, parent)
            if target is None:
                raise ReviewNotFound(f"revision {parent} not found for {task_id}")
            if restored_from is None:
                restored_from = head_rev
        else:
            parent = head_rev if head_rev > 0 else None
            if parent_revision is not None and int(parent_revision) != head_rev:
                raise ValueError(
                    f"revise parent must be current head {head_rev}, got {parent_revision}"
                )
            restored_from = None
        digest = text_digest(content)
        now = self._now_iso()
        revision_id = self._ids.new("rev")
        artifact = artifact or {}
        new_state = (
            ReviewState.DRAFT.value
            if state in (ReviewState.REJECTED, ReviewState.FINAL)
            else row.state
        )
        fields: dict[str, Any] = {
            "current_revision": rev,
            "state": new_state,
            "updated_at": now,
        }
        if validation is not None:
            fields["validation_json"] = self._json(validation)
        if prompt_version is not None:
            fields["prompt_version"] = prompt_version
        if prompt_fingerprint is not None:
            fields["prompt_fingerprint"] = prompt_fingerprint
        if new_input is not None:
            fields["input_json"] = self._json(new_input)
        if source == "restored" and target.input_snapshot:
            fields["input_json"] = target.input_snapshot
        revision_fields = {
            "id": revision_id,
            "task_id": task_id,
            "revision": rev,
            "parent_revision": parent,
            "restored_from": restored_from,
            "source": source,
            "content": content,
            "content_digest": digest,
            "input_snapshot": target.input_snapshot if source == "restored" else fields.get("input_json",row.input_json),
            "output_json": self._json(output) if output is not None else None,
            "validation_json": self._json(validation) if validation is not None else None,
            "artifact_path": artifact.get("path"),
            "artifact_digest": artifact.get("sha256"),
            "request_id": request_id,
            "created_by": actor.user_id,
            "created_at": now,
        }
        try:
            self._store.insert_revision_and_update_task(
                revision_fields=revision_fields, expected_state=row.state, expected_input=row.input_json,
                task_id=task_id,
                task_fields=fields,
            )
        except IntegrityError as exc:
            raise StateConflict(f"revision {rev} already exists for {task_id}") from exc

        if source == "restored":
            self._audit_append(
                "revision.restored",
                task_id=task_id,
                from_revision=head_rev,
                to_revision=rev,
                source_revision=parent,
                actor_id=actor.user_id,
                content_digest=digest,
            )
            self._traj(
                "revision",
                "revision.restore",
                row,
                actor,
                args={"from": head_rev, "to": rev, "source": parent},
                result={"revision": rev, "digest": digest},
                review={"revision": rev},
            )
        else:
            self._audit_append(
                "revision.created",
                task_id=task_id,
                revision=rev,
                parent_revision=parent,
                source=source,
                content_digest=digest,
                actor_id=actor.user_id,
                validation_ok=bool((validation or {}).get("ok")),
                request_id=request_id,
            )
            self._traj(
                "revision",
                "revision.create",
                row,
                actor,
                args={"revision": rev, "parent": parent, "source": source},
                result={"revision": rev, "digest": digest},
                review={"revision": rev},
            )
        revision = self._store.get_revision(task_id, rev)
        assert revision is not None
        return {
            "task_id": task_id,
            "state": new_state,
            "revision": rev,
            "parent_revision": parent,
            "restored_from": restored_from,
            "source": source,
            "content_digest": digest,
            "validation": validation,
            "revision_view": self._revision_view(revision, include_content=True),
        }

    def assert_can_revise(self, task_id: str, actor: Subject) -> dict[str, Any]:
        self.sweep_expired()
        row = self._load_task(task_id, actor)
        self._require_creator(row, actor)
        self._transition(row, ReviewAction.REVISE, actor)
        return {
            "task_id": row.id,
            "state": row.state,
            "current_revision": row.current_revision,
        }

    def assert_can_restore(
        self, task_id: str, target_revision: int, actor: Subject
    ) -> dict[str, Any]:
        self.sweep_expired()
        row = self._load_task(task_id, actor)
        self._require_creator(row, actor)
        self._transition(row, ReviewAction.RESTORE, actor)
        target = int(target_revision)
        if target < 1 or target >= row.current_revision:
            raise ValueError(
                f"restore target must be an earlier revision (1..{row.current_revision - 1}), "
                f"got {target}"
            )
        revision = self._store.get_revision(task_id, target)
        if revision is None:
            raise ReviewNotFound(f"revision {target} not found for {task_id}")
        return {
            "task_id": row.id,
            "state": row.state,
            "current_revision": row.current_revision,
            "target": self._revision_view(revision, include_content=True),
        }

    # ------------------------------------------------------------------
    # 提交 / 审批 / 超时 / 重提 / 定稿
    # ------------------------------------------------------------------
    def submit(
        self, task_id: str, actor: Subject, *, sla_hours: float | None = None, expected_revision: int | None = None
    ) -> dict[str, Any]:
        self.sweep_expired()
        row = self._load_task(task_id, actor)
        self._require_creator(row, actor)
        self._transition(row, ReviewAction.SUBMIT, actor)
        if expected_revision is not None and expected_revision != row.current_revision:
            raise StateConflict("待提交版本已变化")
        if row.current_revision <= 0:
            raise StateConflict("cannot submit a task without a revision")
        selected = self._store.get_revision(task_id,row.current_revision)
        if selected and selected.input_snapshot and selected.input_snapshot != row.input_json and row.scenario_key=="S2":
            raise StateConflict("材料已变化，请先保存或重新起草")
        sla = float(sla_hours if sla_hours is not None else row.sla_hours)
        now_dt = self._now()
        now = now_dt.isoformat()
        due = (now_dt + timedelta(hours=sla)).isoformat()
        review_id = self._ids.new("review")
        review_fields = {
            "id": review_id,
            "task_id": task_id,
            "revision": row.current_revision,
            "action": "submit",
            "state_before": row.state,
            "state_after": "pending_review",
            "submitter_id": actor.user_id,
            "submitter_role": self._roles(actor),
            "reviewer_id": None,
            "reviewer_role": None,
            "reason_code": None,
            "reason_text": None,
            "decided_at": None,
            "due_at": due,
            "created_at": now,
        }
        ok = self._store.cas_submit(
            task_id=task_id, expected_input=row.input_json,
            review_fields=review_fields,
            due_at=due,
            submitted_at=now,
            updated_at=now,
        )
        if not ok:
            raise StateConflict("submit lost a concurrent state change")
        self._audit_append(
            "review.submitted",
            task_id=task_id,
            review_id=review_id,
            revision=row.current_revision,
            submitter_id=actor.user_id,
            submitter_role=self._roles(actor),
            due_at=due,
            previous_state=row.state,
        )
        self._traj(
            "review",
            "review.submit",
            row,
            actor,
            args={"review_id": review_id, "revision": row.current_revision},
            result={"state": "pending_review", "due_at": due},
            review={"review_id": review_id},
        )
        return self.get_task(task_id, actor)

    def resubmit(self, task_id: str, actor: Subject) -> dict[str, Any]:
        self.sweep_expired()
        row = self._load_task(task_id, actor)
        self._require_creator(row, actor)
        self._transition(row, ReviewAction.RESUBMIT, actor)
        previous = self._store.list_reviews(task_id)
        previous_review = previous[-1] if previous else None
        sla = float(row.sla_hours)
        now_dt = self._now()
        now = now_dt.isoformat()
        due = (now_dt + timedelta(hours=sla)).isoformat()
        review_id = self._ids.new("review")
        review_fields = {
            "id": review_id,
            "task_id": task_id,
            "revision": row.current_revision,
            "action": "resubmit",
            "state_before": row.state,
            "state_after": "pending_review",
            "submitter_id": actor.user_id,
            "submitter_role": self._roles(actor),
            "reviewer_id": None,
            "reviewer_role": None,
            "reason_code": None,
            "reason_text": None,
            "decided_at": None,
            "due_at": due,
            "created_at": now,
        }
        ok = self._store.cas_resubmit(
            task_id=task_id,
            review_fields=review_fields,
            due_at=due,
            submitted_at=now,
            updated_at=now,
        )
        if not ok:
            raise StateConflict("resubmit lost a concurrent state change")
        self._audit_append(
            "review.resubmitted",
            task_id=task_id,
            review_id=review_id,
            previous_review_id=previous_review.id if previous_review else None,
            revision=row.current_revision,
            submitter_id=actor.user_id,
            due_at=due,
        )
        self._traj(
            "review",
            "review.resubmit",
            row,
            actor,
            args={"review_id": review_id, "revision": row.current_revision},
            result={"state": "pending_review", "due_at": due},
            review={"review_id": review_id},
        )
        return self.get_task(task_id, actor)

    def decide(
        self,
        review_id: str,
        actor: Subject,
        *,
        decision: str,
        reason_code: str | None = None,
        reason_text: str | None = None,
        confirmed_decisions: list[int] | None = None,
    ) -> dict[str, Any]:
        self.sweep_expired()
        review_row = self._store.get_review(review_id)
        if review_row is None:
            raise ReviewNotFound(f"review not found: {review_id}")
        row = self._store.get_task(review_row.task_id)
        if row is None or row.tenant_id != actor.tenant_id:
            raise ReviewNotFound(f"task not found: {review_row.task_id}")
        self._require_reviewer(actor)
        if review_row.submitter_id == actor.user_id:
            self._audit_append(
                "review.denied_self_review",
                task_id=row.id,
                review_id=review_id,
                revision=review_row.revision,
                submitter_id=review_row.submitter_id,
                actor_id=actor.user_id,
            )
            raise SelfReviewDenied(
                f"submitter {actor.user_id} cannot review their own task {row.id}"
            )
        decision_norm = str(decision or "").strip().lower()
        if decision_norm not in ("approve", "reject"):
            raise ValueError("decision must be 'approve' or 'reject'")
        code, text = validate_reason(
            reason_code, reason_text, required=(decision_norm == "reject")
        )

        # 重复批准（同一审核人）幂等：返回同一结果，不再产生第二份
        if review_row.decided_at is not None:
            if (
                decision_norm == review_row.action
                and (decision_norm == "approve" or (review_row.reason_code == code and review_row.reason_text == text))
                and review_row.reviewer_id == actor.user_id
                and row.state in (ReviewState.APPROVED.value, ReviewState.FINAL.value, ReviewState.REJECTED.value)
                and row.current_revision == review_row.revision
            ):
                return {
                    "review_id": review_row.id,
                    "task_id": row.id,
                    "decision": decision_norm,
                    "state": row.state,
                    "revision": review_row.revision,
                    "final_revision": row.final_revision,
                    "idempotent_replay": True,
                }
            self._audit_append(
                "review.conflict",
                task_id=row.id,
                review_id=review_id,
                revision=review_row.revision,
                actor_id=actor.user_id,
                current_state=row.state,
                existing_action=review_row.action,
                existing_reviewer_id=review_row.reviewer_id,
            )
            raise StateConflict(
                f"review {review_id} already decided ({review_row.action}); "
                f"state={row.state}"
            )
        if row.state != ReviewState.PENDING_REVIEW.value or review_row.revision != row.current_revision:
            self._audit_append(
                "review.conflict",
                task_id=row.id,
                review_id=review_id,
                revision=review_row.revision,
                actor_id=actor.user_id,
                current_state=row.state,
                current_revision=row.current_revision,
            )
            raise StateConflict(
                f"review {review_id} is stale: task state={row.state}, "
                f"current_revision={row.current_revision}, review_revision={review_row.revision}"
            )

        confirmations = {}
        if decision_norm == "approve" and row.scenario_key == "S3":
            revision = self._store.get_revision(row.id, review_row.revision)
            output = self._loads(revision.output_json, {}) if revision else {}
            if not revision or (self._loads(revision.validation_json, {}) or {}).get("ok") is not True:
                raise StateConflict("当前纪要一致性校验未通过，请先核对责任人、期限和参会名单")
            decisions = (output or {}).get("decisions")
            if not isinstance(decisions, list):
                raise StateConflict("当前版本缺少结构化决议，需修订后再审核")
            expected = list(range(1, len(decisions) + 1))
            supplied = [] if confirmed_decisions is None else confirmed_decisions
            if (not isinstance(supplied, list) or any(type(i) is not int for i in supplied)
                    or sorted(supplied) != expected):
                raise StateConflict("请逐条确认当前版本的全部决议")
            confirmations = {"confirmed_decisions": expected}

        new_state = (
            ReviewState.APPROVED.value
            if decision_norm == "approve"
            else ReviewState.REJECTED.value
        )
        now = self._now_iso()
        review_fields = {
            "action": decision_norm,
            "state_after": new_state,
            "reviewer_id": actor.user_id,
            "reviewer_role": self._roles(actor),
            "reason_code": code,
            "reason_text": text,
            "decided_at": now,
        }
        ok = self._store.cas_decide(
            review_id=review_id,
            task_id=row.id,
            new_state=new_state,
            review_fields=review_fields,
            task_fields={"updated_at": now},
        )
        if not ok:
            current = self._store.get_task(row.id)
            self._audit_append(
                "review.conflict",
                task_id=row.id,
                review_id=review_id,
                revision=review_row.revision,
                actor_id=actor.user_id,
                current_state=current.state if current else "unknown",
            )
            raise StateConflict("decide lost a concurrent state change")
        self._audit_append(
            "review.decided",
            task_id=row.id,
            review_id=review_id,
            revision=review_row.revision,
            decision=decision_norm,
            reviewer_id=actor.user_id,
            reviewer_role=self._roles(actor),
            reason_code=code,
            reason_text=text,
            decided_at=now,
            previous_state=row.state,
            **confirmations,
        )
        self._traj(
            "review",
            "review.decide",
            row,
            actor,
            args={
                "review_id": review_id,
                "decision": decision_norm,
                "reason_code": code,
            },
            result={"state": new_state, "revision": review_row.revision},
            review={
                "review_id": review_id,
                "decision": decision_norm,
                "reason_code": code,
            },
        )
        return {
            "review_id": review_id,
            "task_id": row.id,
            "decision": decision_norm,
            "state": new_state,
            "revision": review_row.revision,
            "final_revision": None,
            "idempotent_replay": False,
        }

    def finalize(
        self,
        task_id: str,
        actor: Subject,
        *,
        final_artifact: dict[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        self.sweep_expired()
        row = self._load_task(task_id, actor)
        self._require_creator(row, actor)
        if expected_revision is not None and row.current_revision != expected_revision:
            raise StateConflict("approved revision changed during finalization")
        if row.state == ReviewState.FINAL.value:
            return {
                "task_id": task_id,
                "state": "final",
                "final_revision": row.final_revision,
                "final_artifact": self._final_artifact_view(row),
                "idempotent_replay": True,
            }
        if row.state not in (ReviewState.APPROVED.value, ReviewState.FINAL.value):
            # D2：未批准就尝试定稿 → 先留痕再照原样抛 IllegalTransition（不改变既有裁决）。
            # `FINAL` 的幂等短路在上面已返回，走不到这里（不为幂等重放落 denied 事件）。
            self._audit_append(
                "finalize.denied",
                task_id=task_id,
                state=row.state,
                actor_id=actor.user_id,
                revision=row.current_revision,
            )
        self._transition(row, ReviewAction.FINALIZE, actor)
        head = self._store.head_revision(task_id)
        if head is None:
            raise StateConflict("cannot finalize a task without a revision")
        now = self._now_iso()
        artifact_path = (final_artifact or {}).get("path")
        artifact_digest = (final_artifact or {}).get("sha256")
        if expected_revision is not None and (
            head.revision != expected_revision or artifact_digest != head.content_digest
        ):
            raise StateConflict("final artifact does not match approved revision")
        ok = self._store.cas_finalize(
            task_id=task_id,
            final_revision=head.revision,
            final_artifact_path=artifact_path,
            final_artifact_digest=artifact_digest,
            updated_at=now,
        )
        if not ok:
            current = self._store.get_task(task_id)
            if current is not None and current.state == ReviewState.FINAL.value and current.final_revision == head.revision:
                return {
                    "task_id": task_id,
                    "state": "final",
                    "final_revision": current.final_revision,
                    "final_artifact": self._final_artifact_view(current),
                    "idempotent_replay": True,
                }
            raise StateConflict("finalize lost a concurrent state change")
        self._audit_append(
            "task.finalized",
            task_id=task_id,
            revision=head.revision,
            content_digest=head.content_digest,
            actor_id=actor.user_id,
            artifact_path=artifact_path,
            artifact_digest=artifact_digest,
        )
        self._traj(
            "review",
            "task.finalize",
            row,
            actor,
            args={"revision": head.revision},
            result={"state": "final", "revision": head.revision, "artifact": artifact_path},
            review={"revision": head.revision},
        )
        return {
            "task_id": task_id,
            "state": "final",
            "final_revision": head.revision,
            "final_artifact": (
                self.get_revision(task_id, head.revision, actor)["final_artifact"]
                if artifact_path
                else None
            ),
            "idempotent_replay": False,
        }

    # ------------------------------------------------------------------
    # 超时扫描
    # ------------------------------------------------------------------
    def sweep_expired(self, now: datetime | None = None) -> list[dict[str, Any]]:
        now_dt = now or self._now()
        now_iso = now_dt.isoformat()
        expired: list[dict[str, Any]] = []
        for candidate in self._store.sweep_candidates(now_iso):
            review_row = self._store.pending_review(candidate.id)
            if review_row is None:
                continue
            if not self._store.cas_timeout(
                review_id=review_row.id,
                task_id=candidate.id,
                now_iso=now_iso,
            ):
                continue
            self._audit_append(
                "review.expired",
                task_id=candidate.id,
                review_id=review_row.id,
                revision=review_row.revision,
                due_at=review_row.due_at,
                expired_at=now_iso,
            )
            self._traj(
                "review",
                "review.expire",
                candidate,
                self._system_actor(candidate),
                args={"review_id": review_row.id, "revision": review_row.revision},
                result={"state": "expired", "expired_at": now_iso},
                review={"review_id": review_row.id},
                model_id="system",
            )
            expired.append(
                {
                    "task_id": candidate.id,
                    "review_id": review_row.id,
                    "revision": review_row.revision,
                }
            )
        return expired

    # ------------------------------------------------------------------
    # 查询
    # ------------------------------------------------------------------
    def get_task(
        self, task_id: str, actor: Subject, *, include_content: bool = True
    ) -> dict[str, Any]:
        self.sweep_expired()
        row = self._load_task(task_id, actor)
        return self._task_view(row, include_content=include_content)

    def review_task(
        self, review_id: str, actor: Subject
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """按审批单号取（审批单视图, 任务视图）；用于 API 层做场景门禁。"""
        review_row = self._store.get_review(review_id)
        if review_row is None:
            raise ReviewNotFound(f"review not found: {review_id}")
        task = self.get_task(review_row.task_id, actor, include_content=True)
        review_view = self._review_view(review_row)
        assert review_view is not None
        return review_view, task

    def recover_dsh_sessions(self, task_id: str, root: Path) -> int:
        """Reconcile only local, unambiguous write receipts, including writes before a failed turn."""
        candidates = self.dsh_write_evidence(task_id, root)
        changed = 0
        for row in self._store.list_revisions(task_id):
            matches = candidates.get(row.revision, set())
            if not row.dsh_session_id and len(matches) == 1:
                digest, session = next(iter(matches))
                changed += self._store.bind_dsh_session(task_id, row.revision, digest, session)
        return changed

    @staticmethod
    def dsh_write_evidence(task_id: str, root: Path, *, operation_id: str | None = None, repair_parent_digest: str | None = None):
        from dsh.run_task import session_id_of
        from scenarios.dsh_generator import DSHGenerationError, complete_tool_results, revision_receipts
        candidates: dict[int, set[tuple[str, str]]] = {}
        for path in (root / "dsh").glob("*/meta.json"):
            try:
                meta = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(meta, dict) or meta.get("business_task_id") != task_id:
                    continue
                directed_repair = bool(repair_parent_digest and meta.get("stage") == "revise"
                                       and meta.get("target_revision") == 2
                                       and meta.get("repair_parent_digest") == repair_parent_digest)
                if operation_id:
                    initial = meta.get("stage") == "initial" and meta.get("target_revision") == 1
                    if meta.get("creation_operation_id") != operation_id or not (initial or directed_repair):
                        continue
                lines = (path.parent / "events.jsonl").read_text(encoding="utf-8").splitlines()
                events = [json.loads(line) for line in lines if line.strip()]
                if not all(isinstance(e, dict) for e in events):
                    continue
                session = session_id_of(events)
                if not session or session != meta.get("session_id"):
                    continue
                native_path = path.parent / "session.v4.jsonl"
                if operation_id:
                    with native_path.open(encoding="utf-8") as stream:
                        header = json.loads(next(stream, ""))
                    if not isinstance(header, dict) or header.get("type") != "session" or header.get("id") != session:
                        continue
                rows = complete_tool_results(events, native_path)
                if directed_repair:
                    rows = [r for r in rows if r.get("tool") == "mcp__business__biz_revision_revise"]
                receipts = revision_receipts(rows, task_id, unique_authorship=bool(operation_id))
                if directed_repair and set(receipts) != {2}:
                    continue
            except (OSError, ValueError, DSHGenerationError):
                continue
            for rev, (digest, replay) in receipts.items():
                if not replay:
                    candidates.setdefault(rev, set()).add((digest, session))
        return candidates

    def bind_dsh_session(self, task_id: str, revision: int, digest: str, session_id: str, actor: Subject) -> None:
        row = self._load_task(task_id, actor)
        self._require_creator(row, actor)
        if not session_id or not digest or not self._store.bind_dsh_session(task_id, revision, digest, session_id):
            raise StateConflict("revision identity or existing DSH evidence conflicts")

    def get_revision(self, task_id: str, revision: int, actor: Subject) -> dict[str, Any]:
        self.sweep_expired()
        row = self._load_task(task_id, actor)
        revision_row = self._store.get_revision(row.id, revision)
        if revision_row is None:
            raise ReviewNotFound(f"revision {revision} not found for {task_id}")
        return self._revision_view(revision_row, include_content=True)

    def list_tasks(
        self,
        actor: Subject,
        *,
        state: str | None = None,
        scenario_key: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        self.sweep_expired()
        created_by = (
            None if (actor.roles & REVIEWER_ROLES) else actor.user_id
        )
        rows = self._store.list_tasks(
            tenant_id=actor.tenant_id,
            created_by=created_by,
            state=state,
            scenario_key=scenario_key,
            limit=limit,
            offset=offset,
        )
        total = self._store.count_tasks(
            tenant_id=actor.tenant_id,
            created_by=created_by,
            state=state,
            scenario_key=scenario_key,
        )
        return {
            "items": [self._task_summary(r) for r in rows],
            "total": total,
            "limit": limit,
            "offset": offset,
        }

    def list_queue(
        self,
        actor: Subject,
        *,
        status: str = "pending",
        scenario_key: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        self.sweep_expired()
        self._require_reviewer(actor)
        if status == "pending":
            pairs = self._store.list_pending_queue(
                tenant_id=actor.tenant_id,
                scenario_key=scenario_key,
                limit=limit,
                offset=offset,
            )
            total = self._store.count_pending_queue(
                tenant_id=actor.tenant_id, scenario_key=scenario_key
            )
            items = [self._queue_item(review_row, task) for review_row, task in pairs]
        elif status == "expired":
            rows = self._store.list_tasks(
                tenant_id=actor.tenant_id,
                state=ReviewState.EXPIRED.value,
                scenario_key=scenario_key,
                limit=limit,
                offset=offset,
            )
            total = self._store.count_tasks(
                tenant_id=actor.tenant_id,
                state=ReviewState.EXPIRED.value,
                scenario_key=scenario_key,
            )
            items = []
            for task in rows:
                reviews = self._store.list_reviews(task.id)
                latest = reviews[-1] if reviews else None
                if latest is not None:
                    items.append(self._queue_item(latest, task))
        else:
            raise ValueError("status must be 'pending' or 'expired'")
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    def audit_events(self, task_id: str | None = None) -> list[dict[str, Any]]:
        return self._audit.events(task_id=task_id)

    def verify_audit(self) -> tuple[bool, int | None]:
        return self._audit.verify_chain()

    # ------------------------------------------------------------------
    # 业务门禁（S1 引用核验）
    # ------------------------------------------------------------------
    def gate_block(
        self,
        task_id: str,
        actor: Subject,
        *,
        review_id: str | None,
        gate: str,
        reason: str,
        details: Any = None,
    ) -> None:
        row = self._load_task(task_id, actor)
        self._audit_append(
            "review.gate_blocked",
            task_id=row.id,
            review_id=review_id,
            revision=row.current_revision,
            actor_id=actor.user_id,
            gate=gate,
            reason=reason,
            details=details or {},
        )
        raise GateBlocked(f"{gate}: {reason}")

    # ------------------------------------------------------------------
    # 视图
    # ------------------------------------------------------------------
    def _task_summary(self, row: ReviewTaskRow) -> dict[str, Any]:
        pending = self._store.pending_review(row.id)
        return {
            "id": row.id,
            "scenario_key": row.scenario_key,
            "scenario": row.scenario,
            "title": row.title,
            "state": row.state,
            "current_revision": row.current_revision,
            "final_revision": row.final_revision,
            "created_by": row.created_by,
            "created_role": row.created_role,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "due_at": row.due_at,
            "sla_hours": row.sla_hours,
            "pending_review_id": pending.id if pending else None,
        }

    def _final_artifact_view(self, task: ReviewTaskRow) -> dict[str, Any] | None:
        if not task.final_artifact_path:
            return None
        rev = self._store.get_revision(task.id, task.final_revision) if task.final_revision else None
        view = self._revision_view(rev, include_content=False) or {}
        return {
            "path": task.final_artifact_path, "sha256": task.final_artifact_digest,
            "revision": task.final_revision, "source": "finalized",
            "dsh_session_id": None, "origin_dsh_session_id": view.get("origin_dsh_session_id"),
            "origin_revision": view.get("origin_revision"),
        }

    def _task_view(self, row: ReviewTaskRow, *, include_content: bool) -> dict[str, Any]:
        revisions = self._store.list_revisions(row.id)
        pending = self._store.pending_review(row.id)
        reviews = self._store.list_reviews(row.id)
        head = revisions[-1] if revisions else None
        return {
            "id": row.id,
            "tenant_id": row.tenant_id,
            "scenario_key": row.scenario_key,
            "scenario": row.scenario,
            "title": row.title,
            "state": row.state,
            "current_revision": row.current_revision,
            "final_revision": row.final_revision,
            "created_by": row.created_by,
            "created_role": row.created_role,
            "trace_id": row.trace_id,
            "session_id": row.session_id,
            "input": self._loads(row.input_json, {}),
            "sla_hours": row.sla_hours,
            "due_at": row.due_at,
            "submitted_at": row.submitted_at,
            "prompt_version": row.prompt_version,
            "prompt_fingerprint": row.prompt_fingerprint,
            "policy_fingerprint": row.policy_fingerprint,
            "created_at": row.created_at,
            "updated_at": row.updated_at,
            "validation": self._loads(row.validation_json, None),
            "final_artifact": self._final_artifact_view(row),
            "head": self._revision_view(head, include_content=include_content)
            if head is not None
            else None,
            "revisions": [
                self._revision_view(r, include_content=False) for r in revisions
            ],
            "reviews": [self._review_view(r) for r in reviews],
            "pending_review": self._review_view(pending) if pending else None,
            "allowed_actions": [
                a.value for a in allowed_actions(ReviewState(row.state))
            ],
        }

    def _revision_view(
        self, row: RevisionRow | None, *, include_content: bool
    ) -> dict[str, Any] | None:
        if row is None:
            return None
        origin = row
        while origin is not None and origin.source in ("manual", "restored"):
            parent = origin.parent_revision
            if parent is None or not 0 < parent < origin.revision:
                origin = None
                break
            origin = self._store.get_revision(row.task_id, parent)
        origin_session = origin.dsh_session_id if origin else None
        view: dict[str, Any] = {
            "revision": row.revision,
            "dsh_session_id": row.dsh_session_id,
            "origin_dsh_session_id": origin_session,
            "origin_revision": origin.revision if origin_session else None,
            "parent_revision": row.parent_revision,
            "restored_from": row.restored_from,
            "source": row.source,
            "content_digest": row.content_digest,
            "artifact_path": row.artifact_path,
            "artifact_digest": row.artifact_digest,
            "request_id": row.request_id,
            "created_by": row.created_by,
            "created_at": row.created_at,
            "validation": ReviewService._loads(row.validation_json, None),
        }
        view["final_artifact"] = ({
            "revision": row.revision, "source": "finalized", "path": row.final_artifact_path,
            "sha256": row.final_artifact_digest, "dsh_session_id": None,
            "origin_dsh_session_id": origin_session, "origin_revision": view["origin_revision"],
        } if row.final_artifact_path else None)
        if include_content:
            view["input_snapshot"] = self._loads(row.input_snapshot, None)
            view["content"] = row.content
            view["output"] = ReviewService._loads(row.output_json, None)
        return view

    @staticmethod
    def _review_view(row: ReviewRow | None) -> dict[str, Any] | None:
        if row is None:
            return None
        return {
            "id": row.id,
            "task_id": row.task_id,
            "revision": row.revision,
            "action": row.action,
            "state_before": row.state_before,
            "state_after": row.state_after,
            "submitter_id": row.submitter_id,
            "submitter_role": row.submitter_role,
            "reviewer_id": row.reviewer_id,
            "reviewer_role": row.reviewer_role,
            "reason_code": row.reason_code,
            "reason_text": row.reason_text,
            "decided_at": row.decided_at,
            "due_at": row.due_at,
            "created_at": row.created_at,
        }

    def _queue_item(self, review_row: ReviewRow, task: ReviewTaskRow) -> dict[str, Any]:
        return {
            "review_id": review_row.id,
            "task_id": task.id,
            "title": task.title,
            "scenario_key": task.scenario_key,
            "scenario": task.scenario,
            "state": task.state,
            "revision": review_row.revision,
            "submitter_id": review_row.submitter_id,
            "submitter_role": review_row.submitter_role,
            "submitted_at": task.submitted_at,
            "due_at": task.due_at,
            "created_at": task.created_at,
            "decided_at": review_row.decided_at,
        }


__all__ = ["REVIEWER_ROLES", "REVIEW_POLICY_VERSION", "ReviewService"]
