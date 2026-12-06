"""C2 验收：人审状态机 + 角色分离 + 幂等/并发 + 回退 + SLA + 审计/轨迹。"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta

import pytest

from gov_harness.models import Clearance, FakeClock, SeqIdGen, Subject, text_digest
from gov_harness.trajectory import read_trajectory
from review import (
    DEFAULT_SLA_HOURS,
    REASON_CODES,
    GateBlocked,
    IllegalTransition,
    ReasonCodeInvalid,
    ReviewAction,
    ReviewForbidden,
    ReviewNotFound,
    ReviewService,
    ReviewState,
    SelfReviewDenied,
    StateConflict,
    allowed_actions,
    next_state,
    validate_reason,
)

TASK = "task-r1"


def clerk(user: str = "clerk-01", tenant: str = "t1") -> Subject:
    return Subject(
        user_id=user,
        tenant_id=tenant,
        roles=frozenset({"clerk"}),
        clearance=Clearance.PUBLIC,
    )


def reviewer(user: str = "reviewer-01", tenant: str = "t1") -> Subject:
    return Subject(
        user_id=user,
        tenant_id=tenant,
        roles=frozenset({"reviewer"}),
        clearance=Clearance.INTERNAL,
    )


def admin(user: str = "admin-01", tenant: str = "t1") -> Subject:
    return Subject(
        user_id=user,
        tenant_id=tenant,
        roles=frozenset({"admin"}),
        clearance=Clearance.SENSITIVE,
    )


@pytest.fixture()
def svc(rt):
    service = ReviewService.from_runtime(rt, sla_hours=24.0)
    yield service
    service.close()


def create(svc, *, actor=None, task_id: str = TASK, sla_hours: float | None = None):
    return svc.create_task(
        task_id=task_id,
        scenario_key="S2",
        scenario="doc_draft",
        title="测试任务",
        input_data={"doc_type": "通知"},
        actor=actor or clerk(),
        trace_id=f"tr-{task_id}",
        session_id=f"sess-{task_id}",
        sla_hours=sla_hours,
        prompt_version="S2-doc-draft.v0",
        prompt_fingerprint="sha256:prompt-test",
    )


def add(svc, *, content: str = "第一版正文", actor=None, source: str = "generated", **kwargs):
    return svc.add_revision(
        TASK,
        content=content,
        actor=actor or clerk(),
        output={"draft_md": content},
        validation={"ok": True, "issues": []},
        artifact={"path": f"artifacts/{TASK}/r{content[:2]}/draft.md", "sha256": "sha256:artifact"},
        source=source,
        **kwargs,
    )


def submit(svc, *, actor=None):
    return svc.submit(TASK, actor or clerk())


def pending_id(svc) -> str:
    view = svc.get_task(TASK, reviewer())
    assert view["pending_review"] is not None
    return view["pending_review"]["id"]


def audit_kinds(svc, task_id: str = TASK) -> list[str]:
    return [e["kind"] for e in svc.audit_events(task_id)]


def count_audit(svc, kind: str, task_id: str = TASK) -> int:
    return audit_kinds(svc, task_id).count(kind)


def test_s3_review_requires_all_current_decisions_and_records_them(svc):
    svc.create_task(task_id=TASK, scenario_key="S3", scenario="minutes", title="测试会议",
                    input_data={}, actor=clerk(), trace_id="trace-s3", session_id="session-s3")
    svc.add_revision(TASK, content="决议甲和乙", actor=clerk(),
                     output={"decisions": [{"text": "甲"}, {"text": "乙"}]}, validation={"ok": True})
    review_id = submit(svc)["pending_review"]["id"]
    for partial in (None, [1], [1, 1], [True, 2]):
        with pytest.raises(StateConflict):
            svc.decide(review_id, reviewer(), decision="approve", confirmed_decisions=partial)
    result = svc.decide(review_id, reviewer(), decision="approve", confirmed_decisions=[1, 2])
    assert result["state"] == "approved"
    event = next(e for e in svc.audit_events(TASK) if e["kind"] == "review.decided")
    assert event["fields"]["confirmed_decisions"] == [1, 2]


def test_s3_unresolved_person_cannot_be_approved_even_after_manual_submission(svc):
    svc.create_task(task_id=TASK, scenario_key="S3", scenario="minutes", title="会议交办",
                    input_data={}, actor=clerk(), trace_id="trace-s3", session_id="session-s3")
    svc.add_revision(TASK, content="区政府提请代表审议，个人责任人待确认。", actor=clerk(),
                     output={"decisions": [{"text": "提请代表审议"}]},
                     validation={"ok": False, "issues": [{"code": "owner_not_attendee"}]})
    review_id = submit(svc)["pending_review"]["id"]
    with pytest.raises(StateConflict, match="一致性"):
        svc.decide(review_id, reviewer(), decision="approve", confirmed_decisions=[1])


# ---------------------------------------------------------------------------
# 1. 状态机表
# ---------------------------------------------------------------------------
def test_state_table_is_closed_and_matches_diagram() -> None:
    assert next_state(ReviewState.DRAFT, ReviewAction.SUBMIT) is ReviewState.PENDING_REVIEW
    assert next_state(ReviewState.PENDING_REVIEW, ReviewAction.APPROVE) is ReviewState.APPROVED
    assert next_state(ReviewState.APPROVED, ReviewAction.FINALIZE) is ReviewState.FINAL
    assert next_state(ReviewState.PENDING_REVIEW, ReviewAction.REJECT) is ReviewState.REJECTED
    assert next_state(ReviewState.REJECTED, ReviewAction.REVISE) is ReviewState.DRAFT
    assert next_state(ReviewState.PENDING_REVIEW, ReviewAction.TIMEOUT) is ReviewState.EXPIRED
    assert next_state(ReviewState.EXPIRED, ReviewAction.RESUBMIT) is ReviewState.PENDING_REVIEW
    assert next_state(ReviewState.FINAL, ReviewAction.FINALIZE) is ReviewState.FINAL
    assert next_state(ReviewState.FINAL, ReviewAction.REVISE) is ReviewState.DRAFT

    with pytest.raises(IllegalTransition):
        next_state(ReviewState.DRAFT, ReviewAction.APPROVE)
    with pytest.raises(IllegalTransition):
        next_state(ReviewState.PENDING_REVIEW, ReviewAction.FINALIZE)
    with pytest.raises(IllegalTransition):
        next_state(ReviewState.FINAL, ReviewAction.SUBMIT)
    with pytest.raises(IllegalTransition):
        next_state(ReviewState.FINAL, ReviewAction.RESTORE)

    assert ReviewAction.REVISE in allowed_actions(ReviewState.FINAL)
    assert ReviewAction.RESTORE not in allowed_actions(ReviewState.FINAL)
    assert allowed_actions(ReviewState.PENDING_REVIEW) == (
        ReviewAction.APPROVE,
        ReviewAction.REJECT,
        ReviewAction.TIMEOUT,
    )


def test_validate_reason_unit() -> None:
    assert validate_reason(None, None, required=False) == (None, None)
    with pytest.raises(ReasonCodeInvalid):
        validate_reason(None, None, required=True)
    with pytest.raises(ReasonCodeInvalid):
        validate_reason("不存在的码", None, required=True)
    with pytest.raises(ReasonCodeInvalid):
        validate_reason("其他", None, required=True)
    assert validate_reason("其他", "说明", required=True) == ("其他", "说明")
    assert validate_reason("要素缺失", "  ", required=True) == ("要素缺失", None)


# ---------------------------------------------------------------------------
# 2. 主路径 + 审计/轨迹
# ---------------------------------------------------------------------------
def test_happy_path_submit_approve_finalize(svc, rt) -> None:
    view = create(svc)
    assert view["state"] == "draft"
    assert view["current_revision"] == 0

    rev = add(svc, content="第一版正文")
    assert rev["revision"] == 1
    assert rev["parent_revision"] is None
    assert rev["state"] == "draft"

    view = submit(svc)
    assert view["state"] == "pending_review"
    assert view["pending_review"] is not None
    rid = view["pending_review"]["id"]

    result = svc.decide(rid, reviewer(), decision="approve")
    assert result["state"] == "approved"
    assert result["idempotent_replay"] is False

    decided_row = svc.get_task(TASK, reviewer())["reviews"][0]
    assert decided_row["action"] == "approve"
    assert decided_row["reviewer_id"] == "reviewer-01"
    assert decided_row["reviewer_role"] == "reviewer"
    assert decided_row["decided_at"] is not None

    final = svc.finalize(TASK, clerk())
    assert final["state"] == "final"
    assert final["final_revision"] == 1

    view = svc.get_task(TASK, reviewer())
    assert view["state"] == "final"
    assert view["final_revision"] == 1
    assert view["head"]["content"] == "第一版正文"
    assert allowed_actions(ReviewState(view["state"])) == (
        ReviewAction.FINALIZE,
        ReviewAction.REVISE,
    )

    assert audit_kinds(svc) == [
        "revision.created",
        "review.submitted",
        "review.decided",
        "task.finalized",
    ]
    assert svc.verify_audit() == (True, None)

    records = read_trajectory(rt.trajectory.path, task_id=TASK)
    assert [r["kind"] for r in records] == ["revision", "review", "review", "review"]
    decide_records = [r for r in records if r["tool"] == "review.decide"]
    assert len(decide_records) == 1
    assert decide_records[0]["review"]["decision"] == "approve"
    assert all(r["step"] >= 1000 for r in records)


# ---------------------------------------------------------------------------
# 3. 非法迁移落审计
# ---------------------------------------------------------------------------
def test_illegal_transitions_are_rejected_and_audited(svc) -> None:
    create(svc)
    add(svc)
    with pytest.raises(IllegalTransition):
        svc.finalize(TASK, clerk())
    assert count_audit(svc, "review.invalid_transition") == 1

    submit(svc)
    assert svc.get_task(TASK, reviewer())["state"] == "pending_review"
    with pytest.raises(IllegalTransition):
        submit(svc)
    with pytest.raises(IllegalTransition):
        svc.add_revision(TASK, content="挂起时不能改", actor=clerk())
    with pytest.raises(IllegalTransition):
        svc.resubmit(TASK, clerk())
    with pytest.raises(IllegalTransition):
        svc.finalize(TASK, clerk())
    assert count_audit(svc, "review.invalid_transition") == 5
    assert svc.get_task(TASK, reviewer())["state"] == "pending_review"


# ---------------------------------------------------------------------------
# 4. 角色分离：自审拒绝
# ---------------------------------------------------------------------------
def test_self_review_is_denied_and_audited(svc) -> None:
    actor = reviewer("reviewer-01")
    create(svc, actor=actor)
    add(svc, actor=actor)
    submit(svc, actor=actor)
    rid = pending_id(svc)

    with pytest.raises(SelfReviewDenied):
        svc.decide(rid, actor, decision="approve")

    assert "review.denied_self_review" in audit_kinds(svc)
    assert "review.decided" not in audit_kinds(svc)
    assert svc.get_task(TASK, actor)["state"] == "pending_review"


def test_non_reviewer_cannot_decide(svc) -> None:
    create(svc)
    add(svc)
    submit(svc)
    rid = pending_id(svc)
    with pytest.raises(ReviewForbidden):
        svc.decide(rid, clerk("clerk-02"), decision="approve")
    assert svc.get_task(TASK, reviewer())["state"] == "pending_review"


# ---------------------------------------------------------------------------
# 5. 驳回原因码
# ---------------------------------------------------------------------------
def test_reject_requires_fixed_reason_code(svc) -> None:
    create(svc)
    add(svc)
    submit(svc)
    rid = pending_id(svc)

    with pytest.raises(ReasonCodeInvalid):
        svc.decide(rid, reviewer(), decision="reject")
    with pytest.raises(ReasonCodeInvalid):
        svc.decide(rid, reviewer(), decision="reject", reason_code="乱码")
    with pytest.raises(ReasonCodeInvalid):
        svc.decide(rid, reviewer(), decision="reject", reason_code="其他")
    assert svc.get_task(TASK, reviewer())["state"] == "pending_review"

    result = svc.decide(
        rid,
        reviewer(),
        decision="reject",
        reason_code="要素缺失",
        reason_text="缺少主送机关",
    )
    assert result["state"] == "rejected"
    decide_event = [e for e in svc.audit_events(TASK) if e["kind"] == "review.decided"][0]
    assert decide_event["fields"]["reason_code"] == "要素缺失"
    assert decide_event["fields"]["reason_text"] == "缺少主送机关"
    assert decide_event["fields"]["reviewer_id"] == "reviewer-01"
    decided_row = svc.get_task(TASK, reviewer())["reviews"][0]
    assert decided_row["action"] == "reject"
    assert decided_row["reason_code"] == "要素缺失"
    assert decided_row["reason_text"] == "缺少主送机关"
    assert decided_row["reviewer_id"] == "reviewer-01"
    assert decided_row["decided_at"] is not None


def test_other_reason_requires_text(svc) -> None:
    create(svc)
    add(svc)
    submit(svc)
    rid = pending_id(svc)
    with pytest.raises(ReasonCodeInvalid):
        svc.decide(rid, reviewer(), decision="reject", reason_code="其他", reason_text="  ")
    result = svc.decide(
        rid, reviewer(), decision="reject", reason_code="其他", reason_text="需要人工研判"
    )
    assert result["state"] == "rejected"


# ---------------------------------------------------------------------------
# 6. 驳回 -> 修订 -> 批准
# ---------------------------------------------------------------------------
def test_reject_then_revise_then_approve(svc) -> None:
    create(svc)
    add(svc, content="v1")
    submit(svc)
    rid = pending_id(svc)
    svc.decide(rid, reviewer(), decision="reject", reason_code=REASON_CODES[0], reason_text="缺主送")
    assert svc.get_task(TASK, clerk())["state"] == "rejected"

    rev = add(svc, content="v2（补主送）", source="revised")
    assert rev["revision"] == 2
    assert rev["parent_revision"] == 1
    assert rev["state"] == "draft"
    assert count_audit(svc, "revision.created") == 2

    submit(svc)
    rid2 = pending_id(svc)
    assert rid2 != rid
    result = svc.decide(rid2, reviewer("reviewer-02"), decision="approve")
    assert result["state"] == "approved"
    assert svc.finalize(TASK, clerk())["state"] == "final"
    assert count_audit(svc, "review.decided") == 2


# ---------------------------------------------------------------------------
# 7. 回退到指定 revision
# ---------------------------------------------------------------------------
def test_restore_revision_records_parent_and_audit(svc) -> None:
    create(svc)
    r1 = add(svc, content="v1")
    r2 = add(svc, content="v2", source="revised")
    assert r1["revision"] == 1 and r2["parent_revision"] == 1

    target = svc.assert_can_restore(TASK, 1, clerk())
    assert target["target"]["content"] == "v1"
    assert target["target"]["content_digest"] == text_digest("v1")

    r3 = svc.add_revision(
        TASK,
        content="v1",
        actor=clerk(),
        source="restored",
        parent_revision=1,
        restored_from=2,
        validation={"ok": True, "issues": []},
    )
    assert r3["revision"] == 3
    assert r3["parent_revision"] == 1
    assert r3["restored_from"] == 2
    assert r3["content_digest"] == text_digest("v1")
    assert r3["state"] == "draft"

    restored = [e for e in svc.audit_events(TASK) if e["kind"] == "revision.restored"]
    assert len(restored) == 1
    fields = restored[0]["fields"]
    assert fields["from_revision"] == 2
    assert fields["to_revision"] == 3
    assert fields["source_revision"] == 1

    revisions = svc.get_task(TASK, reviewer())["revisions"]
    assert [(r["revision"], r["parent_revision"], r["source"]) for r in revisions] == [
        (1, None, "generated"),
        (2, 1, "revised"),
        (3, 1, "restored"),
    ]

    with pytest.raises(ValueError):
        svc.assert_can_restore(TASK, 3, clerk())
    with pytest.raises(ValueError):
        svc.assert_can_restore(TASK, 0, clerk())


# ---------------------------------------------------------------------------
# 8. SLA 超时 / 重提 / 默认 SLA
# ---------------------------------------------------------------------------
def test_sla_timeout_then_resubmit(svc, rt) -> None:
    create(svc, sla_hours=1)
    add(svc)
    submit(svc)
    view = svc.get_task(TASK, reviewer())
    submitted = datetime.fromisoformat(view["submitted_at"])
    due = datetime.fromisoformat(view["due_at"])
    assert due - submitted == timedelta(hours=1)

    rt.clock.advance(3601)
    view = svc.get_task(TASK, reviewer())
    assert view["state"] == "expired"
    assert "review.expired" in audit_kinds(svc)
    records = read_trajectory(rt.trajectory.path, task_id=TASK)
    assert any(r["tool"] == "review.expire" for r in records)

    with pytest.raises(IllegalTransition):
        submit(svc)
    view = svc.resubmit(TASK, clerk())
    assert view["state"] == "pending_review"
    assert "review.resubmitted" in audit_kinds(svc)
    rid = view["pending_review"]["id"]
    svc.decide(rid, reviewer("reviewer-02"), decision="approve")
    assert svc.get_task(TASK, reviewer())["state"] == "approved"


def test_default_sla_is_24h(svc) -> None:
    create(svc)
    add(svc)
    submit(svc)
    view = svc.get_task(TASK, reviewer())
    submitted = datetime.fromisoformat(view["submitted_at"])
    due = datetime.fromisoformat(view["due_at"])
    assert due - submitted == timedelta(hours=DEFAULT_SLA_HOURS)
    assert view["sla_hours"] == DEFAULT_SLA_HOURS


def test_sweep_is_idempotent_and_expired_queue(svc, rt) -> None:
    create(svc, sla_hours=1)
    add(svc)
    submit(svc)
    rt.clock.advance(3601)
    first = svc.sweep_expired()
    assert len(first) == 1
    second = svc.sweep_expired()
    assert second == []
    assert count_audit(svc, "review.expired") == 1
    records = read_trajectory(rt.trajectory.path, task_id=TASK)
    assert sum(1 for r in records if r["tool"] == "review.expire") == 1

    queue = svc.list_queue(reviewer(), status="expired")
    assert queue["total"] == 1
    assert queue["items"][0]["task_id"] == TASK
    assert queue["items"][0]["state"] == "expired"
    assert svc.list_queue(reviewer(), status="pending")["total"] == 0


# ---------------------------------------------------------------------------
# 9. 幂等：同一审核人重复批准 / 定稿
# ---------------------------------------------------------------------------
def test_approve_is_idempotent_for_same_reviewer(svc) -> None:
    create(svc)
    add(svc)
    submit(svc)
    rid = pending_id(svc)
    first = svc.decide(rid, reviewer("reviewer-02"), decision="approve")
    assert first["idempotent_replay"] is False
    second = svc.decide(rid, reviewer("reviewer-02"), decision="approve")
    assert second["idempotent_replay"] is True
    assert second["state"] == "approved"
    assert count_audit(svc, "review.decided") == 1

    svc.finalize(TASK, clerk())
    third = svc.decide(rid, reviewer("reviewer-02"), decision="approve")
    assert third["idempotent_replay"] is True
    assert third["state"] == "final"
    assert third["final_revision"] == 1
    assert count_audit(svc, "review.decided") == 1


def test_different_reviewer_after_decision_conflicts(svc) -> None:
    create(svc)
    add(svc)
    submit(svc)
    rid = pending_id(svc)
    svc.decide(rid, reviewer("reviewer-02"), decision="approve")
    with pytest.raises(StateConflict):
        svc.decide(rid, reviewer("reviewer-03"), decision="approve")
    assert count_audit(svc, "review.conflict") == 1
    assert svc.get_task(TASK, reviewer())["state"] == "approved"


def test_finalize_requires_approved_and_is_idempotent(svc) -> None:
    create(svc)
    add(svc)
    with pytest.raises(IllegalTransition):
        svc.finalize(TASK, clerk())
    submit(svc)
    with pytest.raises(IllegalTransition):
        svc.finalize(TASK, clerk())
    rid = pending_id(svc)
    svc.decide(rid, reviewer(), decision="approve")
    first = svc.finalize(TASK, clerk())
    second = svc.finalize(TASK, clerk())
    assert first["final_revision"] == 1
    assert second["idempotent_replay"] is True
    assert second["final_revision"] == 1
    assert count_audit(svc, "task.finalized") == 1
    records = read_trajectory(svc._trajectory.path, task_id=TASK)  # noqa: SLF001 - 测试用
    assert sum(1 for r in records if r["tool"] == "task.finalize") == 1


# ---------------------------------------------------------------------------
# 10. 并发：两人同时审批，恰好一个赢家
# ---------------------------------------------------------------------------
def test_concurrent_approve_one_wins(svc) -> None:
    create(svc)
    add(svc)
    submit(svc)
    rid = pending_id(svc)

    barrier = threading.Barrier(2)
    results: list[dict] = []
    errors: list[BaseException] = []

    def worker(actor: Subject) -> None:
        try:
            barrier.wait(timeout=5)
            results.append(svc.decide(rid, actor, decision="approve"))
        except BaseException as exc:  # noqa: BLE001 - 线程内收集
            errors.append(exc)

    t1 = threading.Thread(target=worker, args=(reviewer("reviewer-02"),))
    t2 = threading.Thread(target=worker, args=(reviewer("reviewer-03"),))
    t1.start()
    t2.start()
    t1.join(timeout=15)
    t2.join(timeout=15)

    assert len(results) == 1, f"results={results} errors={errors}"
    assert len(errors) == 1, f"results={results} errors={errors}"
    assert isinstance(errors[0], StateConflict)
    assert count_audit(svc, "review.decided") == 1
    assert count_audit(svc, "review.conflict") == 1
    assert svc.get_task(TASK, reviewer())["state"] == "approved"
    assert svc.verify_audit() == (True, None)


# ---------------------------------------------------------------------------
# 11. final 不可编辑 + 新周期
# ---------------------------------------------------------------------------
def test_final_is_immutable_and_revise_starts_new_cycle(svc) -> None:
    create(svc)
    add(svc, content="定稿正文")
    submit(svc)
    rid = pending_id(svc)
    svc.decide(rid, reviewer(), decision="approve")
    svc.finalize(TASK, clerk())
    final_view = svc.get_task(TASK, reviewer())
    final_digest = final_view["head"]["content_digest"]
    final_content = final_view["head"]["content"]

    with pytest.raises(IllegalTransition):
        submit(svc)
    with pytest.raises(IllegalTransition):
        svc.assert_can_restore(TASK, 1, clerk())
    assert count_audit(svc, "review.invalid_transition") == 2

    svc.assert_can_revise(TASK, clerk())
    rev = add(svc, content="定稿后的新周期", source="revised")
    assert rev["revision"] == 2
    assert rev["parent_revision"] == 1
    assert rev["state"] == "draft"

    view = svc.get_task(TASK, reviewer())
    assert view["final_revision"] == 1
    revisions = {r["revision"]: r for r in view["revisions"]}
    assert revisions[1]["content_digest"] == final_digest
    assert view["head"]["content"] == "定稿后的新周期"
    assert final_content == "定稿正文"

    # 旧 revision 的批准单在新周期里重复使用 → 冲突，不得返回旧 final
    with pytest.raises(StateConflict):
        svc.decide(rid, reviewer(), decision="approve")
    assert count_audit(svc, "review.conflict") == 1


# ---------------------------------------------------------------------------
# 12. 审计链篡改检测
# ---------------------------------------------------------------------------
def test_audit_chain_detects_tamper(svc, rt) -> None:
    create(svc)
    add(svc)
    submit(svc)
    assert svc.verify_audit() == (True, None)

    path = rt.root / "review_audit.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[0])
    record["fields"]["tampered"] = True
    lines[0] = json.dumps(record, ensure_ascii=False, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    ok, broken = svc.verify_audit()
    assert ok is False
    assert broken == 1


# ---------------------------------------------------------------------------
# 13. 角色 / 租户 / 可见性
# ---------------------------------------------------------------------------
def test_role_and_tenant_visibility(svc) -> None:
    create(svc)
    add(svc)
    other_clerk = clerk("clerk-02")
    other_tenant_reviewer = reviewer("reviewer-09", tenant="t2")

    with pytest.raises(ReviewForbidden):
        svc.get_task(TASK, other_clerk)
    assert svc.list_tasks(other_clerk)["total"] == 0
    assert svc.list_tasks(clerk())["total"] == 1
    assert svc.list_tasks(reviewer())["total"] == 1
    assert svc.list_tasks(admin())["total"] == 1
    with pytest.raises(ReviewForbidden):
        svc.list_queue(clerk())
    with pytest.raises(ReviewForbidden):
        svc.submit(TASK, other_clerk)
    with pytest.raises(ReviewNotFound):
        svc.get_task(TASK, other_tenant_reviewer)
    with pytest.raises(ReviewForbidden):
        svc.assert_can_revise(TASK, other_clerk)

    assert svc.get_revision(TASK, 1, reviewer())["content"] == "第一版正文"

    submit(svc)
    queue = svc.list_queue(reviewer())
    assert queue["total"] == 1
    assert queue["items"][0]["review_id"] == pending_id(svc)
    assert svc.list_queue(admin())["total"] == 1


def test_view_contains_pending_reviews_and_head_content(svc) -> None:
    create(svc)
    add(svc, content="v1")
    submit(svc)
    rid = pending_id(svc)
    view = svc.get_task(TASK, reviewer())
    assert view["pending_review"]["id"] == rid
    assert view["pending_review"]["action"] == "submit"
    assert view["reviews"][0]["action"] == "submit"
    assert view["head"]["content"] == "v1"
    assert "content" not in view["revisions"][0]
    assert "approve" in view["allowed_actions"]
    assert "reject" in view["allowed_actions"]
    assert view["input"] == {"doc_type": "通知"}
    assert view["prompt_version"] == "S2-doc-draft.v0"


def test_revision_digest_and_parent(svc) -> None:
    create(svc)
    r1 = add(svc, content="v1")
    r2 = add(svc, content="v2", source="revised")
    assert r1["parent_revision"] is None
    assert r1["content_digest"] == text_digest("v1")
    assert r2["parent_revision"] == 1
    assert r2["content_digest"] == text_digest("v2")
    assert r2["source"] == "revised"


# ---------------------------------------------------------------------------
# 14. 业务门禁
# ---------------------------------------------------------------------------
def test_gate_block_audits_and_raises(svc) -> None:
    create(svc)
    add(svc)
    submit(svc)
    rid = pending_id(svc)
    with pytest.raises(GateBlocked):
        svc.gate_block(
            TASK,
            reviewer(),
            review_id=rid,
            gate="citation_check",
            reason="quote_not_verbatim",
            details={"doc_id": "doc-pq-001"},
        )
    assert "review.gate_blocked" in audit_kinds(svc)
    assert svc.get_task(TASK, reviewer())["state"] == "pending_review"
