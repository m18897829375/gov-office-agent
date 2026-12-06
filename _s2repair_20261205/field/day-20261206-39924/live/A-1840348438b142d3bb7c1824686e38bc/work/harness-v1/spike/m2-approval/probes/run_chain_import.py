"""T10 chain import: ingest L1 (exec) + L2 (approval) audit NDJSON into one hash chain.

Usage:  python probes/run_chain_import.py
Output: evidence/chain-audit.jsonl + evidence/chain-summary.json
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path

SPIKE = Path(__file__).resolve().parents[1]
HARNESS = SPIKE.parents[1]
sys.path.insert(0, str(HARNESS / "src"))

from gov_harness.audit import AuditLog  # noqa: E402
from gov_harness.models import FakeClock  # noqa: E402

CASES = ["case1-approve", "case2-reject", "case3-failclosed", "case4-timeout"]


def main() -> int:
    evidence = SPIKE / "evidence"
    chain = AuditLog(evidence / "chain-audit.jsonl", FakeClock(datetime(2026, 11, 23, 23, 20, 0)))

    imported: dict[str, int] = {}
    for case in CASES:
        for layer, suffix in (("pre_execute", "exec-audit"), ("approval", "approval-audit")):
            src = evidence / f"{case}-{suffix}.ndjson"
            if not src.is_file():
                raise SystemExit(f"missing audit source: {src}")
            count = chain.import_external(src, exec_layer=layer, source_tag=case)
            imported[f"{case}/{layer}"] = count

    ok, broken = chain.verify_chain()
    events = chain.events()
    layers: dict[str, int] = {}
    kinds: dict[str, int] = {}
    for event in events:
        fields = event.get("fields") or {}
        layers[str(fields.get("exec_layer"))] = layers.get(str(fields.get("exec_layer")), 0) + 1
        kinds[event["kind"]] = kinds.get(event["kind"], 0) + 1

    summary = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "chain_file": str(chain.path),
        "imported": imported,
        "total_events": len(events),
        "layers": layers,
        "kinds": kinds,
        "chain_ok": ok,
        "first_broken_seq": broken,
    }
    out = evidence / "chain-summary.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
