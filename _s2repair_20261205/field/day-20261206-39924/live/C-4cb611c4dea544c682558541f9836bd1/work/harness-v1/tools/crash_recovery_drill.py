"""崩溃恢复生产验证（脚本化）：副作用落盘后、commit 前 `os._exit(9)`。

口径（E145）
------------
1. 子进程调用 `gov.doc.create`，适配器把公文写进本地 JSON（副作用**已落盘**），
   然后在 verify/commit 之前 `os._exit(9)`；
2. 父进程重开同一运行时，先读 journal：
   - 有 `begin`、无 `commit` 的调用 = **TOOL_OUTCOME_UNKNOWN**（不知道副作用是否发生，
     恢复时不得盲目重试）；
   - 本脚本把每条 unknown 写进 `recovery-ledger.jsonl`（可审计的恢复台账）；
3. 调 `gateway.resume(task_id)`：按幂等键**先独立 readback 核对**，核实即提交、
   不再执行适配器；
4. 断言：副作用 0 重复、状态一致（journal 无 pending、tool_call=committed、
   envelope=committed、审计链完整）、`TOOL_OUTCOME_UNKNOWN` 已记录。

本机 dev 形态是 SQLite（`state.db`）+ JSON（`gov_docs.json`）；Postgres 切换见
`docs/p1-postgres-switch.md`（未兑现，不能声称已验证）。

用法
----
    python tools/crash_recovery_drill.py
    python tools/crash_recovery_drill.py --root _wp11_gw/raw/crash-drill --json
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:  # 允许直接 `python tools/crash_recovery_drill.py`
    sys.path.insert(0, str(SRC))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.adapters.gov_doc_stub import (  # noqa: E402
    GOV_DOC_CREATE,
    JsonFileGovDocSystem,
    build_stub_runtime,
)

TOOL_OUTCOME_UNKNOWN = "TOOL_OUTCOME_UNKNOWN"
RECOVERED_BY_READBACK = "RECOVERED_BY_READBACK"
DEFAULT_ROOT = ROOT / "_wp11_gw" / "raw" / "crash-drill"

#: 子进程：写盘成功后、commit 前直接退进程（不是异常，是宕机）
CHILD_SNIPPET = r"""
import os, sys
from pathlib import Path

sys.path.insert(0, os.environ["HARNESS_SRC"])
sys.path.insert(0, os.environ["HARNESS_REPO"])

from gov_harness.cli import make_ctx
from gov_harness.gateway import ApprovalOutcome, ApprovalRequest
from gov_harness.models import ApprovalStatus
from tools.adapters.gov_doc_stub import GOV_DOC_CREATE, build_stub_runtime

def approve(request: ApprovalRequest) -> ApprovalOutcome:
    return ApprovalOutcome(ApprovalStatus.APPROVED, approver="reviewer-02", reason="drill")

root = Path(os.environ["HARNESS_DRILL_ROOT"])
task_id = os.environ["HARNESS_DRILL_TASK"]
stub = build_stub_runtime(root)
ctx = make_ctx(stub.rt, task_id, role="reviewer", approver=approve)
result = stub.gateway.invoke(
    GOV_DOC_CREATE,
    {
        "doc_id": "doc-crash-001",
        "title": "关于停水检修的通知",
        "body": "定于本周六 08:00-18:00 停水检修，请提前储水。",
        "issuing_agency": "县水务局",
        "_crash_after_write": True,
    },
    ctx,
)
print("child survived (unexpected)", result)
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _reset_dir(path: Path) -> Path:
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _atomic_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    os.replace(tmp, path)


def _append_ledger(path: Path, record: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _classify_pending(stub: Any, task_id: str, ledger_path: Path) -> list[dict[str, Any]]:
    """把 `begin 无 commit` 的调用登记为 TOOL_OUTCOME_UNKNOWN（先记录，再恢复）。"""
    plan = stub.journal.plan(task_id)
    records: list[dict[str, Any]] = []
    for entry in plan.pending_entries:
        payload = dict(entry.payload)
        key = payload.get("idempotency_key")
        envelope = stub.store.get_envelope(str(key)) if key else None
        row = stub.store.get_tool_call(str(payload.get("call_id"))) or {}
        record = {
            "schema_version": 1,
            "task_id": task_id,
            "step": int(entry.step),
            "call_id": payload.get("call_id"),
            "tool": payload.get("tool"),
            "idempotency_key": key,
            "journal_phase": entry.phase.value,
            "journal_entry_id": entry.id,
            "envelope_status": (envelope or {}).get("status"),
            "tool_call_status": row.get("status"),
            "outcome": TOOL_OUTCOME_UNKNOWN,
            "reason": "journal begin without commit; side effect may or may not exist",
            "recorded_at": _now(),
        }
        _append_ledger(ledger_path, record)
        records.append(record)
    return records


def run_drill(root: str | Path | None = None, *, child_timeout_s: float = 60.0) -> dict[str, Any]:
    """跑一次完整演练并返回可断言的摘要（失败时抛 AssertionError）。"""
    root_path = _reset_dir(Path(root) if root else Path(DEFAULT_ROOT))

    # 1) 建任务（父进程），然后关库，避免子进程跨进程抢写
    stub = build_stub_runtime(root_path)
    task_id = stub.ids.new("task")
    stub.store.create_task(task_id, "default", "clerk-01")
    stub.close()

    # 2) 子进程：写盘成功 → os._exit(9)
    env = dict(os.environ)
    env.update(
        {
            "HARNESS_SRC": str(SRC),
            "HARNESS_REPO": str(ROOT),
            "HARNESS_DRILL_ROOT": str(root_path),
            "HARNESS_DRILL_TASK": task_id,
        }
    )
    completed = subprocess.run(
        [sys.executable, "-c", CHILD_SNIPPET],
        env=env,
        capture_output=True,
        text=True,
        timeout=child_timeout_s,
    )

    # 3) 崩溃后的外部世界事实（只看副作用，不看进程自述）
    system_after_crash = JsonFileGovDocSystem(root_path / "gov_docs.json")
    effects_after_crash = system_after_crash.count_docs()
    writes_after_crash = system_after_crash.create_writes()

    # 4) 重开运行时：先取证、登记 TOOL_OUTCOME_UNKNOWN，再恢复
    reopened = build_stub_runtime(root_path)
    ledger_path = root_path / "recovery-ledger.jsonl"
    unknown_records = _classify_pending(reopened, task_id, ledger_path)
    plan_before = reopened.journal.plan(task_id)
    rows_before = reopened.store.list_tool_calls(task_id=task_id)
    envelope_before = reopened.store.get_envelope(f"{task_id}:doc-crash-001")
    _atomic_json(
        root_path / "pre-resume-state.json",
        {
            "task_id": task_id,
            "child_returncode": completed.returncode,
            "journal_pending": [int(e.step) for e in plan_before.pending_entries],
            "journal_committed": list(plan_before.committed_steps),
            "tool_calls": rows_before,
            "envelope": envelope_before,
            "unknown_records": unknown_records,
            "effects_after_crash": effects_after_crash,
            "writes_after_crash": writes_after_crash,
        },
    )

    # 5) 恢复：readback 核实即提交，不执行适配器
    results = reopened.gateway.resume(task_id)

    # 6) 恢复后的状态与外部事实
    system_after_resume = JsonFileGovDocSystem(root_path / "gov_docs.json")
    effects_after_resume = system_after_resume.count_docs()
    writes_after_resume = system_after_resume.create_writes()
    plan_after = reopened.journal.plan(task_id)
    rows_after = reopened.store.list_tool_calls(task_id=task_id)
    envelope_after = reopened.store.get_envelope(f"{task_id}:doc-crash-001")
    doc = system_after_resume.get_doc("doc-crash-001")
    audit_ok, audit_reason = reopened.audit.verify_chain()
    task_status = reopened.store.task_status(task_id)
    kinds = reopened.audit.kinds(task_id=task_id)

    summary: dict[str, Any] = {
        "drill": "crash_recovery",
        "verdict_criterion": "E145: side effect persisted, commit not reached, resume must not duplicate",
        "root": str(root_path),
        "task_id": task_id,
        "child_returncode": completed.returncode,
        "child_stderr_tail": (completed.stderr.strip().splitlines() or [""])[-1],
        "journal_pending_before_resume": len(plan_before.pending_entries),
        "journal_pending_after_resume": len(plan_after.pending_entries),
        "journal_committed_after_resume": list(plan_after.committed_steps),
        "tool_outcome_unknown_count": len(unknown_records),
        "tool_outcome_unknown_records": unknown_records,
        "recovery_ledger": str(ledger_path),
        "ledger_outcomes": [TOOL_OUTCOME_UNKNOWN],
        "resumed_calls": len(results),
        "resumed_results": [
            {
                "ok": r.ok,
                "dedup_hit": r.dedup_hit,
                "blocked": r.blocked,
                "error_kind": r.error_kind.value if r.error_kind else None,
                "reason": r.reason,
            }
            for r in results
        ],
        "effects_after_crash": effects_after_crash,
        "effects_after_resume": effects_after_resume,
        "create_writes_after_crash": writes_after_crash,
        "create_writes_after_resume": writes_after_resume,
        "duplicate_side_effects": max(0, writes_after_resume - writes_after_crash),
        "tool_calls_before_resume": len(rows_before),
        "tool_calls_after_resume": len(rows_after),
        "tool_call_status_after_resume": rows_after[0]["status"] if rows_after else None,
        "envelope_status_before_resume": (envelope_before or {}).get("status"),
        "envelope_status_after_resume": (envelope_after or {}).get("status"),
        "task_status": task_status,
        "doc_matches_expected": bool(
            doc
            and doc.get("body") == "定于本周六 08:00-18:00 停水检修，请提前储水。"
            and doc.get("issuing_agency") == "县水务局"
        ),
        "audit_chain_ok": audit_ok,
        "audit_chain_reason": audit_reason,
        "audit_kinds": kinds,
        "state_consistent": False,
        "ok": False,
    }

    # 7) 断言（失败信息写进 summary 再抛，方便 CI 定位）
    problems: list[str] = []
    if completed.returncode != 9:
        problems.append(f"child_returncode={completed.returncode}, expected 9")
    if effects_after_crash != 1:
        problems.append(f"effects_after_crash={effects_after_crash}, expected 1")
    if writes_after_crash != 1:
        problems.append(f"create_writes_after_crash={writes_after_crash}, expected 1")
    if len(unknown_records) != 1:
        problems.append(f"TOOL_OUTCOME_UNKNOWN records={len(unknown_records)}, expected 1")
    if (envelope_before or {}).get("status") != "claimed":
        problems.append(f"envelope_before={envelope_before!r}, expected status=claimed")
    if len(results) != 1 or not results[0].ok or not results[0].dedup_hit:
        problems.append(f"resume results={summary['resumed_results']}, expected one dedup_hit ok")
    if writes_after_resume != 1:
        problems.append(f"create_writes_after_resume={writes_after_resume}, expected 1 (no duplicate)")
    if effects_after_resume != 1:
        problems.append(f"effects_after_resume={effects_after_resume}, expected 1")
    if plan_after.pending_entries:
        problems.append(f"journal still pending: {[e.id for e in plan_after.pending_entries]}")
    if len(rows_after) != 1 or rows_after[0]["status"] != "committed":
        problems.append(f"tool_calls after resume={rows_after}, expected 1 committed")
    if (envelope_after or {}).get("status") != "committed":
        problems.append(f"envelope_after={envelope_after!r}, expected status=committed")
    if not summary["doc_matches_expected"]:
        problems.append("document content/issuer mismatch after resume")
    if not audit_ok:
        problems.append(f"audit chain broken: {audit_reason}")
    if "tool.executed" not in kinds:
        problems.append("audit missing tool.executed after resume")

    summary["state_consistent"] = not problems
    summary["problems"] = problems
    summary["ok"] = not problems
    _atomic_json(root_path / "drill-summary.json", summary)
    reopened.close()
    if problems:
        raise AssertionError("crash recovery drill failed: " + "; ".join(problems))
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="崩溃恢复演练（副作用落盘后、commit 前 os._exit(9)）")
    parser.add_argument("--root", default=str(DEFAULT_ROOT), help="演练工作目录（会被清空）")
    parser.add_argument("--json", action="store_true", help="输出机器可读摘要")
    args = parser.parse_args(argv)
    root = Path(args.root)
    if not root.is_absolute():
        root = ROOT / root
    try:
        summary = run_drill(root)
    except AssertionError as exc:
        print(f"[crash-drill] FAIL: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            "[crash-drill] PASS "
            f"child_exit={summary['child_returncode']} "
            f"unknown={summary['tool_outcome_unknown_count']} "
            f"effects={summary['effects_after_crash']}->{summary['effects_after_resume']} "
            f"duplicates={summary['duplicate_side_effects']} "
            f"journal_pending={summary['journal_pending_after_resume']} "
            f"audit_chain_ok={summary['audit_chain_ok']}"
        )
        print(f"[crash-drill] ledger: {summary['recovery_ledger']}")
        print(f"[crash-drill] summary: {Path(summary['root']) / 'drill-summary.json'}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
