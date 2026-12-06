"""三类故障注入（T21）：F1 读类重试耗尽 / F2 写成功但校验失败 / F3 执行中崩溃重放。

用法（在仓库根目录）：

    python harness-v1/scripts/inject_fault.py            # 全部三类
    python harness-v1/scripts/inject_fault.py --case F2  # 单类
    python harness-v1/scripts/inject_fault.py --out <dir>

不需要 GPU、不联网、不启服务：全部是本地库 + 子进程。
每类输出：任务终态、审计事件序列、死信条数、重复副作用、是否触发补偿。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS / "src") not in sys.path:
    sys.path.insert(0, str(HARNESS / "src"))

from gov_harness.cli import (  # noqa: E402
    _new_task,
    _reset_dir,
    approve_always,
    build_runtime,
    make_ctx,
    run_replay,
)


def _summary(rt, task: str, extra: dict[str, Any]) -> dict[str, Any]:
    metrics = rt.metrics.snapshot()
    data = {
        "task_id": task,
        "task_status": rt.store.task_status(task),
        "audit_kinds": rt.audit.kinds(task_id=task),
        "audit_chain_ok": rt.audit.verify_chain()[0],
        "dead_letters": rt.store.list_dead_letters(),
        "effects": rt.world.record_count(),
        "duplicate_side_effects": metrics["duplicate_side_effects"],
        "retry_rate": metrics["retry_rate"],
    }
    data.update(extra)
    return data


def f1_retry_exhausted(root: Path) -> dict[str, Any]:
    """F1：读类工具持续上游不可用 → 重试耗尽 → 不得进入补偿。"""
    rt = build_runtime(_reset_dir(root / "f1"), max_attempts=2)
    task = _new_task(rt)
    ctx = make_ctx(rt, task, role="clerk", clearance="public")
    result = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1", "_simulate": "upstream"}, ctx)
    data = _summary(
        rt,
        task,
        {
            "fault": "F1_retry_exhausted",
            "ok": result.ok,
            "error_kind": result.error_kind.value if result.error_kind else None,
            "attempts": result.attempts,
            "tool_failed_events": rt.audit.kinds(task_id=task).count("tool.failed"),
            "compensation_triggered": "compensation.applied" in rt.audit.kinds(task_id=task),
        },
    )
    rt.close()
    return data


def f2_verify_failed(root: Path) -> dict[str, Any]:
    """F2：写入成功但回执不符 → verify 失败 → 自动补偿删残留 → blocked。"""
    rt = build_runtime(_reset_dir(root / "f2"))
    task = _new_task(rt)
    ctx = make_ctx(rt, task, role="reviewer", approver=approve_always())
    result = rt.gateway.invoke(
        "lab.write_record",
        {"record_id": "f2-rec", "text": "residual", "_wrong_receipt": True},
        ctx,
    )
    events = [e for e in rt.audit.events() if e["kind"] == "compensation.applied"]
    data = _summary(
        rt,
        task,
        {
            "fault": "F2_verify_failed",
            "ok": result.ok,
            "blocked": result.blocked,
            "reason": result.reason,
            "compensation_triggered": bool(events),
            "compensation_status": events[-1]["fields"]["status"] if events else None,
            "compensation_tool": events[-1]["fields"]["compensation_tool"] if events else None,
        },
    )
    rt.close()
    return data


def f3_crash_replay(root: Path) -> dict[str, Any]:
    """F3：执行中（副作用已发生、提交前）崩溃 → 重放后副作用恰好 1 次。"""
    run_root = _reset_dir(root / "f3")
    summary = run_replay(run_root)
    store_dead: list[dict[str, Any]] = []
    state_db = run_root / "state.db"
    if state_db.is_file():
        from datetime import datetime

        from gov_harness.models import FakeClock
        from gov_harness.state import StateStore

        store = StateStore(state_db, FakeClock(datetime(2026, 11, 24, 0, 0, 0)))
        try:
            store_dead = store.list_dead_letters()
        finally:
            store.close()
    data = {
        "fault": "F3_crash_replay",
        "child_returncode": summary["child_returncode"],
        "effect_count_after_crash": summary["effect_count_after_crash"],
        "effect_count_after_replay": summary["effect_count_after_replay"],
        "duplicate_side_effects": summary["duplicate_side_effects"],
        "audit_chain_ok": summary["audit_chain_ok"],
        "dead_letters": store_dead,
    }
    return data


CASES = {"F1": f1_retry_exhausted, "F2": f2_verify_failed, "F3": f3_crash_replay}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="T21 故障注入")
    parser.add_argument("--case", default="all", choices=[*CASES, "all"])
    parser.add_argument("--out", default=str(HARNESS / "runs" / "fault_injection"))
    args = parser.parse_args(argv)

    out = Path(args.out)
    names = list(CASES) if args.case == "all" else [args.case]
    results: list[dict[str, Any]] = []
    for name in names:
        results.append(CASES[name](out))
    for item in results:
        print(json.dumps(item, ensure_ascii=False, indent=2, sort_keys=True))
    print(f"[fault] {len(results)} 类故障已注入；产物目录 {out}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
