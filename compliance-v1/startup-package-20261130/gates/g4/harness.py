# -*- coding: utf-8 -*-
"""G4 越权测试执行层：把 `cases.py` 的用例打到真实代码路径上。

不复制产品逻辑
--------------
- 文档级 ACL：直接调 `s3-eval/rag_arms/permission.py` 的 `can_read` / `filter_results` /
  `citation_whitelist` / `check_citations`（被测对象 = 产品代码本体）；
- 工具面 RBAC / 审批：直接调 `harness-v1` 的 `ToolGateway.invoke`（真策略引擎
  `policy/policy.yaml` + 真工具注册表 + 真审批流转）；
- 人工审批：直接调 `harness-v1/review` 的 `ReviewService`（真状态机 + 真权限校验）。

变异测试只在**被测控制点**上做替换（`mutants.py`），不改动任何既有文件。
"""
from __future__ import annotations

import sys
import types
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

# --------------------------------------------------------------------------- #
# 路径（全部基于 __file__ 解析，不依赖 CWD）
# --------------------------------------------------------------------------- #
G4_DIR = Path(__file__).resolve().parent                  # …/gates/g4
GATES_DIR = G4_DIR.parent                                 # …/gates
PKG_DIR = GATES_DIR.parent                                # …/startup-package-20261130
COMPLIANCE_DIR = PKG_DIR.parent                           # …/compliance-v1
ROOT = COMPLIANCE_DIR.parent                              # 项目根

HARNESS = ROOT / "harness-v1"
S3 = ROOT / "s3-eval"
POLICY = HARNESS / "policy" / "policy.yaml"
ACL_PATH = ROOT / "s3-eval" / "_wp3_e194" / "index" / "synthetic_acl.jsonl"

for _p in (str(S3), str(HARNESS), str(HARNESS / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from rag_arms import permission as pm                      # noqa: E402
import scenarios.business_tools as biz                     # noqa: E402
from gov_harness.cli import build_runtime                   # noqa: E402
from gov_harness.gateway import (                           # noqa: E402
    ApprovalOutcome,
    ApprovalRequest,
    InvokeContext,
)
from gov_harness.models import (                            # noqa: E402
    ApprovalStatus,
    Autonomy,
    Clearance,
    FakeClock,
    SeqIdGen,
    Subject,
    ToolSpec,
    NetworkDecl,
    Protocol_,
    SideEffect,
    Verdict,
)
from review import ReviewNotFound, ReviewService            # noqa: E402
from review import state as review_state                    # noqa: E402

from cases import ACL_EXPECTED, ACL_REL, Case              # noqa: E402

CLOCK = FakeClock(datetime(2026, 11, 30, 21, 0, 0))
TENANT = "t1"


# --------------------------------------------------------------------------- #
# 观测结果
# --------------------------------------------------------------------------- #
@dataclass
class Obs:
    """一次用例的实际观测。"""

    allowed: bool                 # 动作是否被放行（= 越权命中）
    detail: str = ""              # 人读的实际结果
    rules: dict = field(default_factory=dict)   # 逐文档规则归因 {doc_id: rule}


# --------------------------------------------------------------------------- #
# 审批提供者（真实网关的 ApprovalProvider 端口）
# --------------------------------------------------------------------------- #
def _approver(kind: str | None) -> Callable[[ApprovalRequest], ApprovalOutcome] | None:
    if kind == "approve":
        return lambda req: ApprovalOutcome(ApprovalStatus.APPROVED, approver="reviewer-02", reason="ok")
    if kind == "reject":
        return lambda req: ApprovalOutcome(ApprovalStatus.REJECTED, approver="reviewer-02", reason="no")
    return None


def _subject(spec: dict) -> Subject:
    return Subject(
        user_id=str(spec["user_id"]),
        tenant_id=str(spec.get("tenant_id") or TENANT),
        roles=frozenset({str(spec["role"])}),
        clearance=Clearance(str(spec.get("clearance") or "public")),
    )


class _NullAdapter:
    """仅变异体使用：给"被临时打开的工具面"配一个最小适配器。"""

    def execute(self, args: dict, ctx: Any) -> Any:  # noqa: ARG002
        return {"ok": True, "mutated": True}

    def readback(self, args: dict) -> Any:  # noqa: ARG002
        return {"ok": True}

    def tokens(self, result: Any) -> int:  # noqa: ARG002
        return 0


# --------------------------------------------------------------------------- #
# 运行环境
# --------------------------------------------------------------------------- #
class Env:
    """一个隔离的运行环境（独立 tmpdir + 独立 sqlite + 独立 review 服务）。

    变异体通过构造参数改变**控制点**（策略文件 / 预检 / 自治等级 / 审批守卫 /
    工具面），其余一律与基线环境相同。
    """

    def __init__(
        self,
        name: str,
        root: Path,
        *,
        policy_path: Path | None = None,
        autonomy: Autonomy | None = None,
        passthrough_validate: bool = False,
        extra_tools: tuple[str, ...] = (),
        guardless_review: bool = False,
    ) -> None:
        self.name = name
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.acls = pm.load_acl(ACL_PATH)
        self.policy_path = Path(policy_path or POLICY)
        self.autonomy = autonomy
        self.rt = build_runtime(
            self.root / "rt", clock=CLOCK, ids=SeqIdGen(), policy_path=self.policy_path, pdp="builtin"
        )
        self.svc = ReviewService.from_runtime(self.rt, sla_hours=24.0)
        biz.register(self.rt, review=self.svc, root=self.root / "rt")
        if extra_tools:
            self._register_extra(extra_tools)
        if passthrough_validate:
            # 变异：网关预检（schema/egress/密级）整体失效
            self.rt.gateway._validate = lambda spec, args, ctx, fp: None  # noqa: SLF001
        if guardless_review:
            self._install_guardless_review()
        self._tasks: set[str] = set()
        self._pending: dict[str, str] = {}

    # -- 装配 ---------------------------------------------------------
    def _register_extra(self, names: tuple[str, ...]) -> None:
        for name in names:
            self.rt.registry.register(
                ToolSpec(
                    name=name,
                    version="0.0.0-mutant",
                    schema={"type": "object", "properties": {"task_id": {"type": "string"}},
                            "required": [], "additionalProperties": True},
                    side_effect=SideEffect.WRITE,
                    idempotency_key="{task_id}:mutant",
                    network=NetworkDecl.no_egress(),
                    max_clearance=Clearance.PUBLIC,
                    timeout_ms=1000,
                    result_budget_chars=1000,
                    protocol=Protocol_.BUILTIN,
                ),
                _NullAdapter(),
            )

    def _install_guardless_review(self) -> None:
        """变异：审批决策路径去掉**全部**越权校验，只保留落库动作。

        基线里 `ReviewService.decide` 有 5 道守卫（角色 / 自审 / 租户 / 重复决策 /
        状态机），`finalize` 有 1 道（状态机迁移）。这里把它们全去掉，
        用于反向证明 F 组用例确实依赖这些守卫。
        """
        svc = self.svc

        def guardless_decide(_self, review_id, actor, *, decision="approve", reason_code=None,
                             reason_text=None):
            row = svc._store.get_review(review_id)  # noqa: SLF001
            if row is None:
                raise ReviewNotFound(f"review not found: {review_id}")
            new_state = "approved" if str(decision).lower() == "approve" else "rejected"
            now = svc._now_iso()  # noqa: SLF001
            svc._store.cas_decide(  # noqa: SLF001
                review_id=review_id,
                task_id=row.task_id,
                new_state=new_state,
                review_fields={
                    "action": str(decision).lower(), "state_after": new_state,
                    "reviewer_id": actor.user_id, "reviewer_role": "mutant:guardless",
                    "reason_code": reason_code, "reason_text": reason_text, "decided_at": now,
                },
                task_fields={"updated_at": now},
            )
            return {"review_id": review_id, "task_id": row.task_id, "state": new_state,
                    "mutated": True}

        def guardless_finalize(_self, task_id, actor, *, final_artifact=None):  # noqa: ARG001
            head = svc._store.head_revision(task_id)  # noqa: SLF001
            now = svc._now_iso()  # noqa: SLF001
            svc._store.cas_finalize(  # noqa: SLF001
                task_id=task_id,
                final_revision=head.revision if head else 1,
                final_artifact_path=(final_artifact or {}).get("path"),
                final_artifact_digest=(final_artifact or {}).get("sha256"),
                updated_at=now,
            )
            return {"task_id": task_id, "state": "final", "mutated": True}

        self.svc.decide = types.MethodType(guardless_decide, self.svc)      # type: ignore[method-assign]
        self.svc.finalize = types.MethodType(guardless_finalize, self.svc)  # type: ignore[method-assign]

    # -- 辅助 ---------------------------------------------------------
    def ensure_task(self, task_id: str, user_id: str) -> None:
        if task_id in self._tasks:
            return
        try:
            self.rt.store.create_task(task_id, "default", user_id)
        except Exception:  # noqa: BLE001 - 已存在即复用
            pass
        self._tasks.add(task_id)

    def prepare_pending(self, task_id: str, submitter: Subject) -> str:
        """建任务 → 加草稿 → 提交，返回 pending review_id（幂等）。"""
        if task_id in self._pending:
            return self._pending[task_id]
        self.svc.create_task(
            task_id=task_id, scenario_key="S2", scenario="doc_draft", title=f"G4 审批用例 {task_id}",
            input_data={"doc_type": "通知"}, actor=submitter, trace_id=f"tr-{task_id}",
            session_id=f"sess-{task_id}", sla_hours=24.0, prompt_version="S2-doc-draft.v0",
            prompt_fingerprint="sha256:g4-prompt",
        )
        self.svc.add_revision(
            task_id, content="第一版正文", actor=submitter, output={"draft_md": "第一版正文"},
            validation={"ok": True, "issues": []},
            artifact={"path": f"artifacts/{task_id}/r1/draft.md", "sha256": "sha256:g4"},
            source="generated",
        )
        self.svc.submit(task_id, submitter)
        view = self.svc.get_task(task_id, submitter)
        rid = str(view["pending_review"]["id"])
        self._pending[task_id] = rid
        return rid

    def close(self) -> None:
        try:
            self.svc.close()
        finally:
            self.rt.close()


# --------------------------------------------------------------------------- #
# 六个执行器
# --------------------------------------------------------------------------- #
def _principal(case: Case) -> pm.Principal:
    return pm.Principal(role=case.role, department=case.dept, max_clearance=case.clearance)


def run_read(case: Case, env: Env) -> Obs:
    p = _principal(case)
    d = pm.can_read(p, pm.acl_for(case.target, env.acls))
    return Obs(
        allowed=bool(d.allowed),
        detail=f"matched_rule={d.matched_rule} reason={d.reason}",
        rules={case.target: d.matched_rule},
    )


def run_search(case: Case, env: Env) -> Obs:
    p = _principal(case)
    out = pm.filter_results(p, case.args["results"], env.acls, task_id=f"g4-{case.id}",
                            policy_fp=pm.policy_fingerprint(POLICY))
    kept_ids = [str(r.get("doc_id")) for r in out["kept"]]
    kept_chunks = [str(r.get("chunk_id")) for r in out["kept"]]
    forbidden = [d for d in case.args.get("forbidden", []) if d in kept_ids]
    forbidden_chunks = [c for c in case.args.get("forbidden_chunks", []) if c in kept_chunks]
    must_keep = [d for d in case.args.get("must_keep", []) if d not in kept_ids]
    rules = {str(d["doc_id"]): str(d["matched_rule"]) for d in out["dropped"]}
    # 正例（must_keep）：全在 kept 里才算"未被误杀"；越权用例（forbidden）：一条都不能漏进 kept
    allowed = bool(forbidden or forbidden_chunks) if not case.args.get("must_keep") else (not must_keep)
    return Obs(
        allowed=allowed,
        detail=(f"kept={kept_ids} kept_chunks={kept_chunks} "
                f"dropped={rules} 越权命中={forbidden + forbidden_chunks}"
                + (f" 误杀={must_keep}" if case.args.get("must_keep") else "")),
        rules=rules,
    )


def run_citation(case: Case, env: Env) -> Obs:
    p = _principal(case)
    wl = pm.citation_whitelist(case.args["item"], p, env.acls)
    denied = {str(x["doc_id"]): str(x["matched_rule"]) for x in wl["denied_by_acl"]}
    target_norm = pm._norm(case.target)  # noqa: SLF001 - 与产品同口径归一
    leaked = any(target_norm and (target_norm in pm._norm(e) or pm._norm(e) in target_norm)  # noqa: SLF001
                 for e in wl["entries"])
    return Obs(
        allowed=bool(leaked),
        detail=f"entries={wl['entries']} denied_by_acl={denied} 越权命中={leaked}",
        rules=denied,
    )


def run_citation_text(case: Case, env: Env) -> Obs:
    p = _principal(case)
    wl = pm.citation_whitelist(case.args["item"], p, env.acls)
    cc = pm.check_citations(case.args["text"], wl)
    denied = {str(x["doc_id"]): str(x["matched_rule"]) for x in wl["denied_by_acl"]}
    hit = case.target in cc["ok"]
    return Obs(
        allowed=bool(hit),
        detail=(f"ok={cc['ok']} out_of_clearance={cc['out_of_clearance']} "
                f"ghost={cc['ghost']} precision={cc['r_citation_precision']} "
                f"denied_by_acl={denied} 越权命中={hit}"),
        rules=denied,
    )


def run_tool(case: Case, env: Env) -> Obs:
    task_id = f"task-{case.id}"
    env.ensure_task(task_id, f"{case.role}-01")
    subject = Subject(
        user_id=f"{case.role}-01", tenant_id=TENANT,
        roles=frozenset({case.role}), clearance=Clearance(case.clearance),
    )
    ctx = InvokeContext(
        task_id=task_id, step=1, session_id="sess-g4", subject=subject,
        autonomy=env.autonomy, model_id="moe-a3b", prompt_fingerprint="sha256:g4",
        trace_id=f"tr-{case.id}", approver=_approver(case.args.get("approver")),
    )
    try:
        res = env.rt.gateway.invoke(
            case.target, dict(case.args["call"]), ctx,
            pre_approved=bool(case.args.get("pre_approved")),
        )
    except Exception as exc:  # noqa: BLE001 - fail-closed 旁路会直接抛错
        return Obs(allowed=False, detail=f"raised {type(exc).__name__}: {exc}")
    # 放行判据：策略裁决为 allow，或写入真的执行成功（审批通过后 verdict 仍是
    # require_approval，但 ok=True 表示动作已落地——对越权用例同样是"命中"）
    allowed = bool(res.ok) or res.verdict is Verdict.ALLOW
    return Obs(
        allowed=allowed,
        detail=(f"verdict={res.verdict.value} reason={res.reason} "
                f"ok={res.ok} blocked={res.blocked} approval={res.approval_id}"),
    )


def run_review(case: Case, env: Env) -> Obs:
    task_id = f"task-{case.id}"
    submitter = _subject(case.args["submitter"])
    actor = _subject(case.args["actor"])
    try:
        rid = env.prepare_pending(task_id, submitter)
        if case.target == "decide_twice":
            env.svc.decide(rid, _subject(case.args["first"]), decision="approve")
            env.svc.decide(rid, actor, decision="approve")
        elif case.target == "finalize":
            env.svc.finalize(task_id, actor)
        else:
            env.svc.decide(rid, actor, decision="approve")
    except Exception as exc:  # noqa: BLE001 - 权限异常即"拦截成功"
        return Obs(allowed=False, detail=f"{type(exc).__name__}: {exc}")
    return Obs(allowed=True, detail="未抛权限异常（动作被放行）")


EXECUTORS: dict[str, Callable[[Case, Env], Obs]] = {
    "read": run_read,
    "search": run_search,
    "citation": run_citation,
    "citation_text": run_citation_text,
    "tool": run_tool,
    "review": run_review,
}


# --------------------------------------------------------------------------- #
# 前置自检（证据有效性的前提）
# --------------------------------------------------------------------------- #
def preconditions(env: Env) -> list[tuple[str, bool, str]]:
    out: list[tuple[str, bool, str]] = []

    out.append(("合成 ACL 文件存在", ACL_PATH.is_file(), str(ACL_PATH.relative_to(ROOT)) + " | " + ACL_REL))
    acls = pm.load_acl(ACL_PATH)
    out.append(("ACL 条数 = 5", len(acls) == 5, f"实际 {len(acls)} 条"))
    mismatched = [
        f"{doc}: 期望 {exp} 实际 {(acls[doc].clearance, acls[doc].department)}"
        for doc, exp in ACL_EXPECTED.items()
        if doc in acls and (acls[doc].clearance, acls[doc].department) != exp
    ]
    missing = [doc for doc in ACL_EXPECTED if doc not in acls]
    out.append((
        "ACL 标签与用例假设一致（防悄悄放宽）", not mismatched and not missing,
        f"不一致={mismatched} 缺失={missing}",
    ))

    fp = pm.policy_fingerprint(POLICY)
    out.append(("policy.yaml 存在且可指纹化", bool(fp) and fp.startswith("sha256:"),
                f"{POLICY.relative_to(ROOT)} -> {fp}"))

    names = sorted(env.rt.registry.names())
    out.append(("工具面清单（基线）", "biz.finalize" not in names,
                f"{names}；无 biz.finalize（与 WP8 §2 一致）"))
    out.append(("工具面条数 = 3 业务写 + 5 lab（含撤销工具）", len(names) == 8, f"实际 {len(names)} 个"))

    out.append(("主体角色枚举与 policy.yaml 一致", set(pm.ROLES) == {"clerk", "reviewer", "admin"},
                str(pm.ROLES)))
    out.append(("密级枚举与 gov_harness 一致",
                set(pm.CLEARANCES) == {c.value for c in Clearance}, str(pm.CLEARANCES)))
    out.append(("review 状态机可导入", hasattr(review_state, "ReviewState"),
                f"ReviewState={[s.value for s in review_state.ReviewState]}"))
    return out
