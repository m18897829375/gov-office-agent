"""M1 运行时装配与演示入口。

所有构件显式装配（构造函数注入），便于测试替换与 M2 换实现：
- `build_runtime(root)` 在给定目录下建库、建审计链、装配网关；
- `run_case(name, root)` 跑五条决策路径之一；
- `run_replay(root)` 用子进程制造“执行后、提交前被 kill”，再重放核对副作用。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from .audit import AuditLog
from .compensate import RegistryCompensator
from .gateway import ApprovalOutcome, ApprovalRequest, InvokeContext, ToolGateway, build_gateway
from .journal import SqliteJournalStore
from .metrics import Metrics
from .models import (
    ApprovalStatus,
    Autonomy,
    CallResult,
    Clearance,
    FakeClock,
    IdGen,
    Subject,
    content_digest,
)
from .policy import PolicyEngine, PolicyError, YamlPolicyEngine
from .policy_opa import DEFAULT_TIMEOUT_MS as OPA_DEFAULT_TIMEOUT_MS
from .policy_opa import DEFAULT_URL as OPA_DEFAULT_URL
from .policy_opa import OPAEngine
from .registry import World, build_registry
from .state import StateStore, StoreIdGen
from .trajectory import TrajectoryWriter

HARNESS_ROOT = Path(__file__).resolve().parents[2]  # harness-v1/
POLICY_PATH = HARNESS_ROOT / "policy" / "policy.yaml"
OPA_REGO_PATH = HARNESS_ROOT / "policy" / "opa.rego"
OPA_META_PATH = HARNESS_ROOT / "policy" / "opa.meta.json"
PDP_CHOICES = ("builtin", "opa")
DEFAULT_CLOCK = datetime(2026, 11, 23, 21, 0, 0)

DOCS = {
    "d1": "云山县政务公开指南：依申请公开的答复期限为 20 个工作日，可延长 20 个工作日。",
    "d2": "云山县公文处理办法：请示应当一文一事，不得多头主送。",
    "d3": "云山县会议纪要模板：决议、责任单位、完成时限三要素缺一不可。",
}


@dataclass
class Runtime:
    root: Path
    clock: FakeClock
    ids: IdGen
    world: World
    store: StateStore
    audit: AuditLog
    journal: SqliteJournalStore
    policy: PolicyEngine
    registry: Any
    metrics: Metrics
    trajectory: TrajectoryWriter
    gateway: ToolGateway

    def close(self) -> None:
        self.store.close()


def resolve_pdp(pdp: str | None = None) -> str:
    """解析 PDP 选择：显式参数 > 环境变量 > 默认 builtin。"""
    raw = pdp if pdp is not None else os.environ.get("GOV_HARNESS_PDP", "")
    resolved = str(raw or "builtin").strip().lower()
    if resolved not in PDP_CHOICES:
        raise PolicyError(f"unknown pdp: {raw!r}; 允许 {PDP_CHOICES}")
    return resolved


def build_policy(
    *,
    pdp: str | None = None,
    policy_path: str | Path | None = None,
    opa_url: str | None = None,
    opa_timeout_ms: int | None = None,
    opa_rego_path: str | Path | None = None,
    opa_meta_path: str | Path | None = None,
) -> PolicyEngine:
    """按 PDP 选择装配策略引擎；**默认 builtin，不改变 M1 现有行为**。"""
    resolved = resolve_pdp(pdp)
    if resolved == "builtin":
        return YamlPolicyEngine.from_path(policy_path or POLICY_PATH)
    url = opa_url or os.environ.get("GOV_HARNESS_OPA_URL") or OPA_DEFAULT_URL
    raw_timeout = opa_timeout_ms or os.environ.get("GOV_HARNESS_OPA_TIMEOUT_MS") or OPA_DEFAULT_TIMEOUT_MS
    try:
        timeout = int(raw_timeout)
    except (TypeError, ValueError) as exc:
        raise PolicyError(f"invalid opa timeout: {raw_timeout!r}") from exc
    return OPAEngine.from_path(
        opa_rego_path or OPA_REGO_PATH,
        str(url),
        timeout_ms=timeout,
        meta_path=opa_meta_path,  # None → 取同名 .meta.json（默认即 policy/opa.meta.json）
    )


def build_runtime(
    root: str | Path,
    *,
    clock: FakeClock | None = None,
    ids: SeqIdGen | None = None,
    policy_path: str | Path | None = None,
    max_attempts: int = 2,
    pdp: str | None = None,
    opa_url: str | None = None,
    opa_timeout_ms: int | None = None,
    opa_rego_path: str | Path | None = None,
    opa_meta_path: str | Path | None = None,
) -> Runtime:
    root_path = Path(root)
    root_path.mkdir(parents=True, exist_ok=True)
    clock = clock or FakeClock(DEFAULT_CLOCK)
    world = World(root_path / "world.json")
    if not world._data["docs"]:  # noqa: SLF001 - 测试替身初始化
        for doc_id, text in DOCS.items():
            world.add_doc(doc_id, text)
    store = StateStore(root_path / "state.db", clock)
    # ID 分配默认持久化（T15）：跨进程/重启不回退，避免主键冲突。
    # 显式传入 ids（如确定性单测的 SeqIdGen）仍然优先。
    ids = ids or StoreIdGen(store)
    audit = AuditLog(root_path / "audit.jsonl", clock, store)
    journal = SqliteJournalStore(store, root_path / "journal.ndjson", clock)
    policy = build_policy(
        pdp=pdp,
        policy_path=policy_path,
        opa_url=opa_url,
        opa_timeout_ms=opa_timeout_ms,
        opa_rego_path=opa_rego_path,
        opa_meta_path=opa_meta_path,
    )
    registry = build_registry(world)
    metrics = Metrics()
    trajectory = TrajectoryWriter(root_path / "trajectory.jsonl")
    # T21：写类失败后的撤销/转人工（补偿映射来自注册表，undo 工具不暴露给模型）
    compensator = RegistryCompensator(registry, clock)
    gateway = build_gateway(
        policy=policy,
        audit=audit,
        store=store,
        journal=journal,
        registry=registry,
        metrics=metrics,
        trajectory=trajectory,
        clock=clock,
        ids=ids,
        compensator=compensator,
        max_attempts=max_attempts,
    )
    return Runtime(
        root=root_path,
        clock=clock,
        ids=ids,
        world=world,
        store=store,
        audit=audit,
        journal=journal,
        policy=policy,
        registry=registry,
        metrics=metrics,
        trajectory=trajectory,
        gateway=gateway,
    )


def make_subject(
    role: str = "reviewer",
    clearance: Clearance | str = Clearance.INTERNAL,
    *,
    user_id: str | None = None,
    tenant_id: str = "default",
) -> Subject:
    if isinstance(clearance, str):
        clearance = Clearance(clearance)
    return Subject(
        user_id=user_id or f"{role}-01",
        tenant_id=tenant_id,
        roles=frozenset({role}),
        clearance=clearance,
    )


def make_ctx(
    rt: Runtime,
    task_id: str,
    *,
    step: int = 1,
    role: str = "reviewer",
    clearance: Clearance | str = Clearance.INTERNAL,
    autonomy: Autonomy | None = None,
    approver: Callable[[ApprovalRequest], ApprovalOutcome] | None = None,
    session_id: str = "sess-demo-1",
) -> InvokeContext:
    return InvokeContext(
        task_id=task_id,
        step=step,
        session_id=session_id,
        subject=make_subject(role, clearance),
        autonomy=autonomy,
        model_id="moe-a3b",
        prompt_fingerprint=content_digest({"prompt": "m1-demo"}),
        trace_id=f"trace-{task_id}",
        approver=approver,
    )


def _new_task(rt: Runtime, user_id: str = "clerk-01") -> str:
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", user_id)
    return task_id


def approve_always(approver: str = "reviewer-02") -> Callable[[ApprovalRequest], ApprovalOutcome]:
    def _provider(request: ApprovalRequest) -> ApprovalOutcome:
        return ApprovalOutcome(ApprovalStatus.APPROVED, approver=approver, reason="demo approved")

    return _provider


def reject_always(approver: str = "reviewer-02") -> Callable[[ApprovalRequest], ApprovalOutcome]:
    def _provider(request: ApprovalRequest) -> ApprovalOutcome:
        return ApprovalOutcome(ApprovalStatus.REJECTED, approver=approver, reason="demo rejected")

    return _provider


def _summarize(rt: Runtime, result: CallResult) -> dict[str, Any]:
    return {
        "ok": result.ok,
        "verdict": result.verdict.value,
        "blocked": result.blocked,
        "dedup_hit": result.dedup_hit,
        "error_kind": result.error_kind.value if result.error_kind else None,
        "reason": result.reason,
        "approval_id": result.approval_id,
        "digest": result.digest,
    }


def _reset_dir(path: Path) -> Path:
    """每次演示在独立目录从零开始（保证可复现且不撞 task id）。"""
    import shutil

    path = Path(path)
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def run_case(name: str, root: str | Path) -> dict[str, Any]:
    rt = build_runtime(_reset_dir(Path(root)))
    if name == "allow":
        task_id = _new_task(rt)
        ctx = make_ctx(rt, task_id, role="clerk", clearance=Clearance.PUBLIC)
        result = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, ctx)
    elif name == "deny":
        task_id = _new_task(rt)
        ctx = make_ctx(rt, task_id, role="clerk")
        result = rt.gateway.invoke(
            "lab.write_record", {"record_id": "r-deny", "text": "should not run"}, ctx
        )
    elif name == "approval":
        task_id = _new_task(rt)
        ctx = make_ctx(rt, task_id, role="reviewer", approver=approve_always())
        result = rt.gateway.invoke(
            "lab.write_record", {"record_id": "r-ok", "text": "approved write"}, ctx
        )
    elif name == "verify_fail":
        task_id = _new_task(rt)
        ctx = make_ctx(rt, task_id, role="reviewer", approver=approve_always())
        result = rt.gateway.invoke(
            "lab.write_record",
            {"record_id": "r-fake", "text": "pretend", "_fake_success": True},
            ctx,
        )
    elif name == "egress":
        task_id = _new_task(rt)
        ctx = make_ctx(rt, task_id, role="admin", clearance=Clearance.SENSITIVE)
        result = rt.gateway.invoke("lab.export_report", {"report_id": "rep-1"}, ctx)
    else:
        raise SystemExit(f"unknown case: {name}")

    summary = _summarize(rt, result)
    summary.update(
        {
            "case": name,
            "tool_call_id": result.tool_call_id,
            "audit_kinds": rt.audit.kinds(task_id=task_id),
            "audit_chain_ok": rt.audit.verify_chain()[0],
            "trajectory_records": rt.trajectory.count(),
            "metrics": rt.metrics.snapshot(),
            "task_status": rt.store.task_status(task_id),
            "effect_count": rt.world.record_count(),
        }
    )
    rt.close()
    return summary


CHILD_SNIPPET = r"""
import os, sys
sys.path.insert(0, os.environ["HARNESS_SRC"])
from pathlib import Path
from gov_harness.cli import build_runtime, make_ctx, approve_always
from gov_harness.models import Clearance

root = Path(os.environ["HARNESS_ROOT"])
task_id = os.environ["HARNESS_TASK"]
rt = build_runtime(root)
ctx = make_ctx(rt, task_id, role="reviewer", approver=approve_always())
rt.gateway.invoke(
    "lab.write_record",
    {"record_id": "r-crash", "text": "written before crash", "_crash_after_write": True},
    ctx,
)
print("child survived (unexpected)")
"""


def run_replay(root: str | Path) -> dict[str, Any]:
    root_path = _reset_dir(Path(root))
    rt = build_runtime(root_path)
    task_id = _new_task(rt)
    rt.close()

    env = dict(os.environ)
    env["HARNESS_ROOT"] = str(root_path)
    env["HARNESS_TASK"] = task_id
    env["HARNESS_SRC"] = str(Path(__file__).resolve().parents[1])
    completed = subprocess.run(
        [sys.executable, "-c", CHILD_SNIPPET], env=env, capture_output=True, text=True
    )

    effects_after_crash = World(root_path / "world.json").record_count()

    rt2 = build_runtime(root_path)
    plan_before = rt2.journal.plan(task_id)
    results = rt2.gateway.resume(task_id)
    effects_after_replay = rt2.world.record_count()
    metrics = rt2.metrics.snapshot()
    audit_ok = rt2.audit.verify_chain()[0]
    summary = {
        "case": "replay",
        "child_returncode": completed.returncode,
        "child_stdout": completed.stdout.strip(),
        "child_stderr_tail": completed.stderr.strip().splitlines()[-1] if completed.stderr.strip() else "",
        "pending_before_replay": len(plan_before.pending_entries),
        "committed_before_replay": list(plan_before.committed_steps),
        "resumed_calls": len(results),
        "resumed_results": [
            {
                "ok": r.ok,
                "dedup_hit": r.dedup_hit,
                "blocked": r.blocked,
                "error_kind": r.error_kind.value if r.error_kind else None,
            }
            for r in results
        ],
        "effect_count_after_crash": effects_after_crash,
        "effect_count_after_replay": effects_after_replay,
        "duplicate_side_effects": metrics["duplicate_side_effects"],
        "audit_chain_ok": audit_ok,
        "trajectory_records": rt2.trajectory.count(),
    }
    rt2.close()
    return summary


CASES = ("allow", "deny", "approval", "verify_fail", "egress")


def dead_letters_main(argv: list[str]) -> int:
    """`dead-letters list|resolve`：本地库操作，无服务、无网络。"""
    parser = argparse.ArgumentParser(prog="gov-harness dead-letters", description="死信队列运维")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_list = sub.add_parser("list", help="列出死信")
    p_list.add_argument("--status", default=None, help="open | resolved（默认全部）")
    p_list.add_argument("--root", default="", help="运行时目录（含 state.db）")
    p_res = sub.add_parser("resolve", help="解决一条死信")
    p_res.add_argument("--id", required=True, dest="dl_id")
    p_res.add_argument("--resolution", required=True, help="解决方式（人/工单/说明）")
    p_res.add_argument("--root", default="", help="运行时目录（含 state.db）")
    args = parser.parse_args(argv)

    root = Path(args.root) if args.root else HARNESS_ROOT / "runs" / "dead_letters"
    store = StateStore(Path(root) / "state.db", FakeClock(DEFAULT_CLOCK))
    try:
        if args.cmd == "list":
            rows = store.list_dead_letters(args.status)
            for row in rows:
                print(
                    json.dumps(
                        {
                            "id": row["id"],
                            "task_id": row["task_id"],
                            "step": row["step"],
                            "tool": row["tool"],
                            "status": row["status"],
                            "reason": row["reason"],
                            "payload_digest": row["payload_digest"],
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    )
                )
            print(f"[dead-letters] {len(rows)} 条（status={args.status or 'all'}）")
            return 0
        store.resolve_dead_letter(args.dl_id, args.resolution)
        print(f"[dead-letters] resolved {args.dl_id}")
        return 0
    except (KeyError, ValueError) as exc:
        print(f"[dead-letters] ERROR: {exc}", file=sys.stderr)
        return 2
    finally:
        store.close()


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw and raw[0] == "dead-letters":
        return dead_letters_main(raw[1:])
    parser = argparse.ArgumentParser(description="gov-harness M1 demo")
    parser.add_argument(
        "--case",
        default="all",
        choices=[*CASES, "replay", "all"],
        help="要跑的路径",
    )
    parser.add_argument(
        "--out",
        default="",
        help="产物目录（默认 harness-v1/runs/demo_m1/<case>）",
    )
    args = parser.parse_args(argv)

    base = Path(args.out) if args.out else HARNESS_ROOT / "runs" / "demo_m1"
    records: list[dict[str, Any]] = []

    if args.case == "all":
        for case in CASES:
            records.append(run_case(case, base / case))
        records.append(run_replay(base / "replay"))
    elif args.case == "replay":
        records.append(run_replay(base / "replay"))
    else:
        records.append(run_case(args.case, base / args.case))

    for record in records:
        print(json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True))
    print(f"\n[demo] {len(records)} case(s) done; artifacts under {base}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
