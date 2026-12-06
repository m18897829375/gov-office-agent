#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""K 臂 A（自研 journal）的崩溃/恢复工作负载。

子命令：
  newtask —— 仅创建任务（不产生副作用），打印 task id
  crash   —— 第 1 步 read、第 2 步 write（副作用落盘后 os._exit(9)）
  resume  —— gateway.resume(task) 后继续第 3 步，输出汇总 JSON
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 本地布局 arms/ -> k-durable/ -> experiments/ -> harness-v1/src；
# 远端可用 HARNESS_SRC 直接指向 src 目录。
DEFAULT_SRC = HERE.parents[2] / "src"
SRC = Path(os.environ.get("HARNESS_SRC", str(DEFAULT_SRC))).resolve()
sys.path.insert(0, str(SRC))

from gov_harness.cli import approve_always, build_runtime, make_subject  # noqa: E402
from gov_harness.gateway import InvokeContext  # noqa: E402
from gov_harness.models import Clearance, content_digest  # noqa: E402


def _ctx(task: str, step: int) -> InvokeContext:
    return InvokeContext(
        task_id=task,
        step=step,
        session_id="k-durable-session",
        subject=make_subject("reviewer", Clearance.INTERNAL),
        autonomy=None,
        model_id="moe-a3b",
        prompt_fingerprint=content_digest({"prompt": "k-durable"}),
        trace_id=f"trace-{task}",
        approver=approve_always(),
    )


def _summ(result) -> dict:
    return {
        "ok": result.ok,
        "verdict": result.verdict.value,
        "blocked": result.blocked,
        "dedup_hit": result.dedup_hit,
        "reason": result.reason,
    }


def cmd_newtask(root: Path) -> dict:
    rt = build_runtime(root)
    task = rt.ids.new("task")
    rt.store.create_task(task, "default", "reviewer-01")
    rt.close()
    return {"task": task}


def cmd_crash(root: Path, task: str) -> dict:
    rt = build_runtime(root)
    step1 = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, _ctx(task, 1))
    write_args = {
        "record_id": "k-durable-claim",
        "text": "side effect for durability experiment",
        "_crash_after_write": True,
    }
    # 正常情况这里不会返回（进程在第 2 步副作用后被 os._exit(9)）
    step2 = rt.gateway.invoke("lab.write_record", write_args, _ctx(task, 2))
    print(json.dumps({"unexpected": True, "step1": _summ(step1), "step2": _summ(step2)}, ensure_ascii=False))
    return {}


def cmd_resume(root: Path, task: str) -> dict:
    rt = build_runtime(root)
    # T15 修复后：ID 分配已持久化（StateStore.id_sequence + StoreIdGen），
    # 重启进程不会再回退到 tc-0001，无需任何实验侧续号 workaround。
    t0 = time.perf_counter()
    plan = rt.journal.plan(task)
    resumed = rt.gateway.resume(task)
    step3 = rt.gateway.invoke("lab.read_doc", {"doc_id": "d1"}, _ctx(task, 3))
    internal_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    metrics = rt.metrics.snapshot()
    out = {
        "task": task,
        "pending_before_resume": len(plan.pending_entries),
        "committed_before_resume": list(plan.committed_steps),
        "resumed": [
            {
                "ok": r.ok,
                "dedup_hit": r.dedup_hit,
                "blocked": r.blocked,
                "error_kind": r.error_kind.value if r.error_kind else None,
                "reason": r.reason,
            }
            for r in resumed
        ],
        "step3": _summ(step3),
        "effect_count": rt.world.record_count(),
        "duplicate_side_effects": metrics.get("duplicate_side_effects"),
        "audit_chain_ok": rt.audit.verify_chain()[0],
        "resume_internal_ms": internal_ms,
    }
    rt.close()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("newtask", "crash", "resume"))
    ap.add_argument("--root", required=True)
    ap.add_argument("--task", default="")
    args = ap.parse_args()
    root = Path(args.root)
    if args.cmd == "newtask":
        out = cmd_newtask(root)
    elif args.cmd == "crash":
        if not args.task:
            raise SystemExit("--task required")
        out = cmd_crash(root, args.task)
    else:
        if not args.task:
            raise SystemExit("--task required")
        out = cmd_resume(root, args.task)
    print(json.dumps(out, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
