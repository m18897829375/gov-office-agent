#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T12: ingest the M2 plugin audit NDJSON files into ONE hash chain and verify it.

Usage:
  python import_chain.py --exec-audit <ndjson> --approval-audit <ndjson> --chain <out.ndjson>

Outputs a JSON summary on stdout and writes <chain>.summary.json next to the chain.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # harness-v1/
sys.path.insert(0, str(ROOT / "src"))

from gov_harness.audit import AuditLog  # noqa: E402
from gov_harness.models import SystemClock  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exec-audit", required=True)
    ap.add_argument("--approval-audit", required=True)
    ap.add_argument("--chain", required=True)
    args = ap.parse_args()

    chain = Path(args.chain)
    if chain.exists():
        chain.unlink()
    for suffix in (".imports.json", ".summary.json"):
        side = chain.with_name(chain.name + suffix)
        if side.exists():
            side.unlink()

    log = AuditLog(chain, SystemClock())
    first_exec = log.import_external(args.exec_audit, exec_layer="pre_execute", source_tag="m2-closed-a3")
    first_appr = log.import_external(args.approval_audit, exec_layer="approval", source_tag="m2-closed-a3")
    # idempotency: importing the same files again must add nothing
    second_exec = log.import_external(args.exec_audit, exec_layer="pre_execute", source_tag="m2-closed-a3")
    second_appr = log.import_external(args.approval_audit, exec_layer="approval", source_tag="m2-closed-a3")

    ok, first_broken = log.verify_chain()
    events = log.events()
    kinds = Counter(e.get("kind") for e in events)
    layers = Counter((e.get("fields") or {}).get("exec_layer") for e in events)

    summary = {
        "chain_file": str(chain),
        "ingested": {"exec": first_exec, "approval": first_appr},
        "second_import": {"exec": second_exec, "approval": second_appr},
        "total_events": len(events),
        "kinds": dict(kinds),
        "layers": dict(layers),
        "chain_ok": ok,
        "first_broken_seq": first_broken,
    }
    out = chain.with_name(chain.name + ".summary.json")
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
