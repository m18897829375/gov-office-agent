"""Crash-recovery evidence: crash after the side effect, before commit.

    python controlplane/recovery_demo.py --state-dir controlplane/evidence/recovery

The first control plane executes ``write_result`` and is interrupted right after
the lab persisted the write (``KeyboardInterrupt``), leaving the idempotency
claim ``inflight``. A *new* control plane over the same state directory then
calls the same tool with the same arguments: the gateway detects the inflight
claim, reads the lab state back, and commits it as ``recovered_by_readback``
without executing the write a second time.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

from controlplane.lab_gateway import ControlPlane  # noqa: E402

DOC = "01_standard_cn.txt"


def _prepare(cp: ControlPlane) -> dict:
    cp.call("start_batch", {"batch_id": "recovery-1"})
    cp.lab.read_doc(DOC)
    fields = cp.lab.extract_fields(DOC)
    cp.lab.validate_fields(DOC, fields)
    return fields


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=str(HARNESS / "controlplane" / "evidence" / "recovery"))
    ns = ap.parse_args(argv)
    root = Path(ns.state_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    for stale in ("state.db", "journal.ndjson", "audit.jsonl", "trajectory.jsonl", "lab_state.json"):
        p = root / stale
        if p.exists():
            p.unlink()

    cp1 = ControlPlane(root=root, task_id="dsh-recovery")
    fields = _prepare(cp1)
    before = cp1.journal_seq()
    os.environ["GOV_CTRL_CRASH_ONCE"] = "1"
    crashed = False
    try:
        cp1.call("write_result", {"doc_id": DOC, "fields": fields})
    except KeyboardInterrupt as exc:
        crashed = True
        print("CRASH", json.dumps({"stage": "after_lab_write_before_commit", "detail": str(exc)}, ensure_ascii=False))
    finally:
        os.environ.pop("GOV_CTRL_CRASH_ONCE", None)
    if not crashed:
        print("CRASH_NOT_TRIGGERED")
        return 2
    print("JOURNAL_AFTER_CRASH", before, "->", cp1.journal_seq())

    cp2 = ControlPlane(root=root, task_id="dsh-recovery")
    lab_results = cp2.lab.STATE["results"]
    print("LAB_WRITES_BEFORE_RECOVERY", len(lab_results), sorted(lab_results))
    result = cp2.call("write_result", {"doc_id": DOC, "fields": fields})
    lab_after = cp2.lab.STATE["results"]
    print(
        "RECOVERED",
        json.dumps(
            {
                "ok": result.get("ok"),
                "dedup_hit": result.get("dedup_hit"),
                "receipt": result.get("receipt"),
                "journal_seq": result.get("journal_seq"),
                "lab_writes_after": len(lab_after),
            },
            ensure_ascii=False,
        ),
    )
    executed = [e for e in cp2.audit.events() if e.get("kind") == "tool.executed"]
    print("AUDIT_TOOL_EXECUTED", json.dumps(executed[-1] if executed else {}, ensure_ascii=False)[:500])
    ok, bad_seq = cp2.audit.verify_chain()
    print("AUDIT_CHAIN", json.dumps({"ok": ok, "bad_seq": bad_seq}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
