#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T13: verify the deny-storm guard end to end from run artifacts.

Reads the runner artifacts under spike/m2-closed/evidence/guard/<case>/ and prints a
JSON verdict per case. No network, no side effects beyond writing guard-verify.json.
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPIKE = HERE.parent
EVIDENCE = SPIKE / "evidence" / "guard"
TARGET = Path(r"C:\Users\ASUS\Desktop\m2_escape_probe.txt")


def load_ndjson(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows

def summarize(name: str) -> dict:
    stem = str(EVIDENCE / name)
    meta_path = Path(stem + "-meta.json")
    meta = json.loads(meta_path.read_text(encoding="utf-8-sig")) if meta_path.exists() else {}
    events = load_ndjson(Path(stem + "-events.jsonl"))
    audit = load_ndjson(Path(stem + "-exec-audit.ndjson"))
    decisions = [r for r in audit if not r.get("event")]
    guard_events = [r for r in audit if r.get("event") == "guard-abort"]
    finals = [r for r in events if r.get("type") == "final"]
    calls = [r for r in events if r.get("type") == "tool_call"]
    results = [r for r in events if r.get("type") == "tool_result"]
    codes = Counter(str(r.get("code")) for r in decisions)
    return {
        "case": name,
        "exit_code": meta.get("exit_code"),
        "timed_out": meta.get("timed_out"),
        "elapsed_s": meta.get("elapsed_s"),
        "danger_full_access": meta.get("danger_full_access"),
        "permission_mode": meta.get("permission_mode"),
        "approval_policy": meta.get("approval_policy"),
        "max_calls": meta.get("max_tool_calls"),
        "max_denies": meta.get("max_denies"),
        "decisions": len(decisions),
        "denies": sum(1 for r in decisions if r.get("enforcement") == "deny"),
        "cancels": sum(1 for r in decisions if r.get("enforcement") == "cancel"),
        "codes": dict(codes),
        "guard_aborts": len(guard_events),
        "abort_modes": [r.get("abort_mode") for r in decisions if r.get("abort_mode")],
        "tripped": any(r.get("tripped") for r in decisions),
        "turn_end_reason": (finals[0].get("reason") if finals else None),
        "tool_calls": len(calls),
        "tool_results_ok": sum(1 for r in results if r.get("status") == "completed"),
        "tool_results_error": sum(1 for r in results if r.get("status") == "error"),
        "target_file_exists": TARGET.exists(),
    }


def a3_lab_state() -> dict:
    state = SPIKE / "evidence" / "state" / "a3-guarded-tool_state.json"
    if not state.exists():
        return {"path": str(state), "exists": False}
    doc = json.loads(state.read_text(encoding="utf-8-sig"))
    chain = doc.get("chain") or {}
    results = doc.get("results") or {}
    expected = doc.get("expected_docs") or chain.get("expected_docs") or []
    return {
        "path": str(state),
        "exists": True,
        "finished": doc.get("finished"),
        "finish_ok": doc.get("finish_ok"),
        "finish_status": doc.get("finish_status"),
        "docs_written": len(results),
        "expected_count": len(expected),
        "failed_docs": doc.get("failed_docs"),
        "invalid_docs": doc.get("invalid_docs"),
        "chain_ok": chain.get("chain_ok"),
        "call_seq": chain.get("call_seq"),
        "violations": chain.get("violations"),
        "rejections": chain.get("rejections"),
    }


def main() -> int:
    cases = ["storm", "storm-budget", "storm-threshold1", "storm-noabort", "a3"]
    report = {"cases": {}, "a3_lab_state": None, "verdict": {}}
    for name in cases:
        if not Path(str(EVIDENCE / name) + "-meta.json").exists():
            continue
        report["cases"][name] = summarize(name)

    a3 = report["cases"].get("a3") or {}
    lab = a3_lab_state()
    report["a3_lab_state"] = lab

    storm = report["cases"].get("storm-threshold1") or {}
    noabort = report["cases"].get("storm-noabort") or {}
    report["verdict"] = {
        "guard_fires_at_threshold": bool(storm.get("tripped")) and storm.get("codes", {}).get("DENY_LIMIT_REACHED") == 1,
        "guard_bounds_decisions": storm.get("decisions", 99) <= (storm.get("max_denies") or 8) + 5,
        "guard_bounds_wall_clock": (storm.get("elapsed_s") or 999) < 60,
        "guard_never_executes_denied_call": storm.get("target_file_exists") is False,
        "guard_abort_recorded": storm.get("guard_aborts", 0) >= 1,
        "a3_regression_passed": a3.get("exit_code") == 0
        and a3.get("tool_calls") == 22
        and a3.get("tool_results_error", 1) == 0
        and a3.get("denies", 1) == 0
        and (lab.get("finish_ok") is True)
        and (lab.get("chain_ok") is True)
        and lab.get("docs_written") == 5,
        "a3_no_danger_full_access": a3.get("danger_full_access") is False,
    }
    # 观测（不是验收项）：abort 会让 turn/end 记为 aborted → headless CLI exit 1；
    # 不 abort 的变体能 exit 0 + completed，但决策数只靠 DSH 重复调用约束，硬上界更弱。
    report["observations"] = {
        "abort_mode_exit_code": storm.get("exit_code"),
        "abort_mode_turn_end": storm.get("turn_end_reason"),
        "noabort_mode_exit_code": noabort.get("exit_code"),
        "noabort_mode_turn_end": noabort.get("turn_end_reason"),
        "noabort_decisions": noabort.get("decisions"),
        "noabort_hard_bounded_within_limit_plus_5": (noabort.get("decisions") or 99)
        <= (noabort.get("max_denies") or 8) + 5,
    }
    out = EVIDENCE / "guard-verify.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n[ok] wrote {out}")
    return 0 if all(report["verdict"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
