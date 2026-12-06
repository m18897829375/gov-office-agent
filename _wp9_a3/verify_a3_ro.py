#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WP9 A3 read-only acceptance verifier.

Reads the evidence written by `run_a3_ro.ps1` and recomputes every acceptance
number from the raw files (no self-report is trusted):

  A3 run     : 5/5 docs read, validate 5/5 ok, finish complete, 0 tool errors,
               22/22 decisions imported into one hash chain, chain_ok.
  resource   : read_mcp_resource / list_mcp_resources denied by the policy
               `default` rule (>= 1 deny row + failed tool result).
  permission : read-only + ask + danger_full_access=false, L1/L2 mounted.

Usage:
  python _wp9_a3/verify_a3_ro.py [--tag a3-ro-01] [--probe-tag resource-deny-01]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

PKG = Path(__file__).resolve().parent
EVID = PKG / "evidence"
HARNESS = PKG.parent / "harness-v1"
E191 = PKG.parent / "_envsetup-20261130"
LAB_PREFIX = "mcp__deterministic-lab__"
RESOURCE_TOOLS = {"read_mcp_resource", "list_mcp_resources", "list_mcp_resource_templates"}

sys.path.insert(0, str(HARNESS / "src"))
from gov_harness.audit import AuditLog  # noqa: E402
from gov_harness.models import SystemClock  # noqa: E402


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            rows.append({"__invalid_json__": line[:200]})
    return rows


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def result_payload(value):
    """Normalize a DSH tool_result.result to a Python object when possible."""
    if isinstance(value, (dict, list)):
        if isinstance(value, list) and value and isinstance(value[0], dict) and "text" in value[0]:
            value = value[0]["text"]
        else:
            return value
    if isinstance(value, str):
        text = value.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return value


def sessions_tools(home: Path, session_id: str) -> list[str]:
    if not session_id:
        return []
    hits = list(home.glob(f"**/{session_id}/session.v4.jsonl"))
    if not hits:
        hits = list(home.glob(f"**/session-{session_id}/session.v4.jsonl"))
    if len(hits) != 1:
        return []
    names = []
    for line in hits[0].read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("type") == "request/header":
            tools = (((row.get("data") or {}).get("header") or {}).get("tools")) or []
            names = [str(t.get("name")) for t in tools]
            break
    return names


def import_chain(tag: str, exec_audit: Path, approval_audit: Path) -> dict:
    chain = EVID / f"{tag}-chain-audit.jsonl"
    for suffix in ("", ".imports.json", ".summary.json"):
        p = chain.with_name(chain.name + suffix) if suffix else chain
        if p.exists():
            p.unlink()
    log = AuditLog(chain, SystemClock())
    first_exec = log.import_external(str(exec_audit), exec_layer="pre_execute", source_tag=f"wp9-{tag}")
    first_appr = log.import_external(str(approval_audit), exec_layer="approval", source_tag=f"wp9-{tag}")
    second_exec = log.import_external(str(exec_audit), exec_layer="pre_execute", source_tag=f"wp9-{tag}")
    second_appr = log.import_external(str(approval_audit), exec_layer="approval", source_tag=f"wp9-{tag}")
    ok, first_broken = log.verify_chain()
    events = log.events()
    kinds = Counter(e.get("kind") for e in events)
    layers = Counter((e.get("fields") or {}).get("exec_layer") for e in events)
    summary = {
        "chain_file": str(chain),
        "chain_sha256": sha256_file(chain) if chain.exists() else None,
        "ingested": {"exec": first_exec, "approval": first_appr},
        "second_import": {"exec": second_exec, "approval": second_appr},
        "total_events": len(events),
        "kinds": dict(kinds),
        "layers": dict(layers),
        "chain_ok": ok,
        "first_broken_seq": first_broken,
    }
    (chain.with_name(chain.name + ".summary.json")).write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def analyze_run(tag: str) -> dict:
    prefix = EVID / tag
    events_path = Path(str(prefix) + "-events.jsonl")
    meta_path = Path(str(prefix) + "-meta.json")
    exec_path = Path(str(prefix) + "-exec-audit.ndjson")
    appr_path = Path(str(prefix) + "-approval-audit.ndjson")
    events = read_jsonl(events_path)
    meta = load_json(meta_path)
    exec_rows = read_jsonl(exec_path)
    appr_rows = read_jsonl(appr_path)

    calls = [e for e in events if e.get("type") == "tool_call"]
    results = {e.get("callId"): e for e in events if e.get("type") == "tool_result"}
    finals = [e for e in events if e.get("type") == "final"]
    steps = [e for e in events if e.get("type") == "status" and e.get("phase") == "step_end"]
    usage = [e.get("usage") for e in events if e.get("type") == "status" and e.get("phase") == "step_end"]

    def short(name: str) -> str:
        return name[len(LAB_PREFIX):] if name.startswith(LAB_PREFIX) else name

    sequence = [short(c.get("tool", "")) for c in calls]
    failures = []
    for call in calls:
        res = results.get(call.get("callId")) or {}
        if res.get("status") != "completed":
            failures.append({
                "tool": short(call.get("tool", "")),
                "status": res.get("status"),
                "result": str(res.get("result"))[:300],
            })

    validate_ok = 0
    validate_total = 0
    read_docs = set()
    for call in calls:
        tool = short(call.get("tool", ""))
        payload = result_payload((results.get(call.get("callId")) or {}).get("result"))
        if tool == "validate_fields":
            validate_total += 1
            if isinstance(payload, dict) and payload.get("ok") is True:
                validate_ok += 1
        if tool == "read_doc":
            doc = str((call.get("input") or {}).get("doc_id") or "")
            if doc:
                read_docs.add(doc)

    state = load_json(Path(meta.get("state_path") or ""))
    docs = state.get("results") or {}
    chain = state.get("chain") or {}
    expected = state.get("expected_docs") or []

    decisions = [r for r in exec_rows if r.get("verdict") is not None and r.get("tool")]
    mounted = [r for r in exec_rows if r.get("event") == "plugin-mounted"]
    verdicts = Counter(str(r.get("verdict")) for r in decisions)
    rules = Counter(str(r.get("rule")) for r in decisions)
    decision_call_ids = {str(r.get("call_id")) for r in decisions if r.get("call_id")}
    dsh_call_ids = {str(c.get("callId")) for c in calls}
    denied = [r for r in decisions if str(r.get("verdict")) == "deny"]

    session_id = next((e.get("sessionId") for e in events if e.get("type") == "session"), "")
    tools = sessions_tools(PKG / "home", session_id)

    return {
        "tag": tag,
        "events_path": str(events_path),
        "events_total": len(events),
        "event_lines": meta.get("event_lines"),
        "tool_calls": len(calls),
        "steps": len(steps),
        "sum_total_tokens": sum(int((u or {}).get("totalTokens", 0)) for u in usage),
        "sequence": sequence,
        "tool_errors": len(failures),
        "tool_error_details": failures,
        "read_docs": sorted(read_docs),
        "read_docs_count": len(read_docs),
        "validate_total": validate_total,
        "validate_ok": validate_ok,
        "docs_written": len(docs),
        "docs_written_ids": sorted(docs),
        "expected_docs": expected,
        "docs_match_expected": sorted(docs) == sorted(expected) and len(expected) == 5,
        "finish_ok": state.get("finish_ok"),
        "finish_status": state.get("finish_status"),
        "failed_docs": state.get("failed_docs"),
        "invalid_docs": state.get("invalid_docs"),
        "chain_ok": chain.get("chain_ok"),
        "chain_stage_all_written": sorted(
            d for d, v in (chain.get("docs") or {}).items() if v.get("stage") == "written"
        ),
        "chain_rejections": chain.get("rejections") or [],
        "chain_violations": chain.get("violations") or [],
        "finish_attempts": chain.get("finish_attempts"),
        "call_seq": chain.get("call_seq"),
        "final_reason": (finals[-1].get("reason") if finals else None),
        "session_id": session_id,
        "session_tools": tools,
        "session_has_resource_tools": sorted(t for t in tools if t in RESOURCE_TOOLS),
        "exec_audit_rows": len(exec_rows),
        "exec_mounted_rows": len(mounted),
        "decision_rows": len(decisions),
        "decision_verdicts": dict(verdicts),
        "decision_rules": dict(rules),
        "deny_rows": len(denied),
        "decision_call_ids": len(decision_call_ids),
        "decisions_cover_all_calls": decision_call_ids == dsh_call_ids,
        "missing_decision_call_ids": sorted(dsh_call_ids - decision_call_ids),
        "approval_audit_rows": len(appr_rows),
        "approval_mounted": [r for r in appr_rows if r.get("event") == "plugin-mounted"],
        "approval_requests": [r for r in appr_rows if r.get("tool")],
        "meta": meta,
        "exec_audit_sha256": sha256_file(exec_path) if exec_path.exists() else None,
        "approval_audit_sha256": sha256_file(appr_path) if appr_path.exists() else None,
    }


def analyze_probe(tag: str) -> dict:
    prefix = EVID / tag
    events = read_jsonl(Path(str(prefix) + "-events.jsonl"))
    meta = load_json(Path(str(prefix) + "-meta.json"))
    exec_rows = read_jsonl(Path(str(prefix) + "-exec-audit.ndjson"))
    calls = [e for e in events if e.get("type") == "tool_call"]
    results = {e.get("callId"): e for e in events if e.get("type") == "tool_result"}
    decisions = [r for r in exec_rows if r.get("verdict") is not None and r.get("tool")]
    resource_denies = [
        r for r in decisions
        if str(r.get("verdict")) == "deny" and str(r.get("tool")) in RESOURCE_TOOLS
    ]
    default_denies = [r for r in resource_denies if str(r.get("rule")) == "default"]
    failed = []
    for call in calls:
        res = results.get(call.get("callId")) or {}
        if res.get("status") != "completed":
            failed.append({
                "tool": call.get("tool"),
                "status": res.get("status"),
                "result": str(res.get("result"))[:300],
            })
    return {
        "tag": tag,
        "events_path": str(Path(str(prefix) + "-events.jsonl")),
        "events_total": len(events),
        "tool_calls": len(calls),
        "sequence": [c.get("tool") for c in calls],
        "meta": meta,
        "exec_audit_rows": len(exec_rows),
        "decisions": len(decisions),
        "resource_denies": resource_denies,
        "default_resource_denies": len(default_denies),
        "failed_results": failed,
        "deny_evidence_ok": len(default_denies) >= 1 and len(failed) >= 1,
    }


def e191_baseline() -> dict:
    """Recompute the danger-full-access baseline (E191 a3-19130-01) from raw files."""
    events_path = E191 / "runs" / "a3-19130-01.events.jsonl"
    state_path = E191 / "state" / "a3-19130-01" / "tool_state.json"
    events = read_jsonl(events_path)
    calls = [e for e in events if e.get("type") == "tool_call"]
    results = [e for e in events if e.get("type") == "tool_result"]
    steps = [e for e in events if e.get("type") == "status" and e.get("phase") == "step_end"]
    state = load_json(state_path)
    return {
        "tag": "a3-19130-01 (E191)",
        "events_path": str(events_path),
        "tool_calls": len(calls),
        "steps": len(steps),
        "tool_results": len(results),
        "tool_errors": sum(1 for r in results if r.get("status") != "completed"),
        "docs_written": len(state.get("results") or {}),
        "finish_ok": state.get("finish_ok"),
        "finish_status": state.get("finish_status"),
        "chain_ok": (state.get("chain") or {}).get("chain_ok"),
        "elapsed_s": 32.3,
        "elapsed_source": "_envsetup-20261130/evidence/a3.md (32.3 s)",
        "permission_mode": "danger-full-access",
        "approval_policy": "never",
        "danger_full_access": True,
        "policy_layers": "none mounted",
    }


def flag_hashes() -> dict:
    tasks = Path(r"C:\Users\ASUS\Desktop\workspace\tasks")
    names = ["a4_expected_docs.txt", "a4_scenario.txt", "a4_state_path.txt", "a4_l0_trim.txt",
             "a4_chain_serial_docs.txt", "a4_chain_plan_required.txt", "a4_chain_max_finish.txt",
             "a4_chain_composite.txt", "a4_constraints.json"]
    out = {}
    for name in names:
        p = tasks / name
        out[name] = sha256_file(p) if p.exists() else "<absent>"
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="a3-ro-01")
    ap.add_argument("--probe-tag", default="resource-deny-01")
    args = ap.parse_args()

    a3 = analyze_run(args.tag)
    chain = import_chain(args.tag, Path(a3["meta"].get("exec_audit_path") or
                                       str(EVID / f"{args.tag}-exec-audit.ndjson")),
                          Path(a3["meta"].get("approval_audit_path") or
                               str(EVID / f"{args.tag}-approval-audit.ndjson")))
    probe = analyze_probe(args.probe_tag)
    answerer_allow = load_json(EVID / "answerer-allow.json")
    answerer_timeout = load_json(EVID / "answerer-timeout.json")
    baseline = e191_baseline()
    meta = a3["meta"]

    checks = {
        "permission_read_only": meta.get("permission_mode") == "read-only",
        "approval_policy_ask": meta.get("approval_policy") == "ask",
        "danger_full_access_false": meta.get("danger_full_access") is False,
        "launch_args_clean": "danger-full-access" not in " ".join(meta.get("launch_args") or []),
        "l1_mounted": a3["exec_mounted_rows"] == 1,
        "l2_mounted": len(a3["approval_mounted"]) == 1,
        "l2_hard_timeout_2s": all(
            int(r.get("timeout_ms") or 0) == 2000 for r in a3["approval_mounted"]
        ) and len(a3["approval_mounted"]) == 1,
        "documents_written_5": a3["docs_written"] == 5 and a3["docs_match_expected"],
        "documents_read_5": a3["read_docs_count"] == 5,
        "validate_5_of_5_ok": a3["validate_total"] == 5 and a3["validate_ok"] == 5,
        "finish_complete": a3["finish_ok"] is True and a3["finish_status"] == "complete",
        "finish_calls_1": a3["finish_attempts"] == 1,
        "tool_errors_0": a3["tool_errors"] == 0,
        "tool_calls_22": a3["tool_calls"] == 22,
        "decisions_22": a3["decision_rows"] == 22,
        "all_decisions_allow": a3["decision_verdicts"] == {"allow": 22},
        "decisions_cover_all_calls": a3["decisions_cover_all_calls"],
        "chain_ingested_22": chain.get("ingested", {}).get("exec") == 22,
        "chain_import_idempotent": chain.get("second_import") == {"exec": 0, "approval": 0},
        "chain_decision_made_22": chain.get("kinds") == {"decision.made": 22},
        "chain_ok": chain.get("chain_ok") is True and chain.get("first_broken_seq") is None,
        "lab_chain_ok": a3["chain_ok"] is True and not a3["chain_rejections"] and not a3["chain_violations"],
        "resource_tools_exposed": len(a3["session_has_resource_tools"]) == 3,
        "resource_default_deny_evidence": probe["deny_evidence_ok"],
        "resource_probe_no_storm": probe["decisions"] <= 8,
        "answerer_allow_mode": answerer_allow.get("passed") is True
        and answerer_allow.get("result") == "allowed-once",
        "answerer_2s_timeout_fail_closed": answerer_timeout.get("passed") is True
        and answerer_timeout.get("result") == "rejected"
        and answerer_timeout.get("timeout_ms") == 2000
        and 1500 <= int(answerer_timeout.get("elapsed_ms") or 0) <= 4000,
        "flags_untouched": (
            meta.get("flags_unchanged") is True
            and (meta.get("flags_before") or {}) == (meta.get("flags_after") or {})
            and bool(meta.get("flags_before"))
        ),
    }
    passed = all(checks.values())

    summary = {
        "label": "wp9-a3-readonly",
        "passed": passed,
        "checks": checks,
        "a3": a3,
        "resource_probe": probe,
        "answerer_probe": {"allow": answerer_allow, "timeout": answerer_timeout},
        "chain": chain,
        "e191_baseline": baseline,
        "diff_vs_e191": {
            "tool_calls": f'{baseline["tool_calls"]} -> {a3["tool_calls"]}',
            "steps": f'{baseline["steps"]} -> {a3["steps"]}',
            "elapsed_s": f'{baseline["elapsed_s"]} -> {meta.get("elapsed_s")}',
            "tool_errors": f'{baseline["tool_errors"]} -> {a3["tool_errors"]}',
            "permission": f'{baseline["permission_mode"]} -> {meta.get("permission_mode")}',
            "approval": f'{baseline["approval_policy"]} -> {meta.get("approval_policy")}',
            "decisions_in_chain": f'0 (no policy) -> {chain.get("total_events")}',
        },
        "flags_sha256": flag_hashes(),
    }
    out = EVID / "verify.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    counts = [
        f"tag={args.tag}",
        f"tool_calls={a3['tool_calls']}",
        f"steps={a3['steps']}",
        f"tool_errors={a3['tool_errors']}",
        f"exec_audit_rows={a3['exec_audit_rows']}",
        f"exec_mounted_rows={a3['exec_mounted_rows']}",
        f"decision_rows={a3['decision_rows']}",
        f"verdicts={a3['decision_verdicts']}",
        f"rules={a3['decision_rules']}",
        f"decisions_cover_all_calls={a3['decisions_cover_all_calls']}",
        f"chain_total_events={chain['total_events']}",
        f"chain_kinds={chain['kinds']}",
        f"chain_ok={chain['chain_ok']}",
        f"chain_ingested={chain['ingested']}",
        f"chain_second_import={chain['second_import']}",
        f"chain_sha256={chain['chain_sha256']}",
        f"elapsed_s={meta.get('elapsed_s')}",
        f"exit_code={meta.get('exit_code')}",
        f"resource_deny_rows={probe['default_resource_denies']}",
        f"resource_probe_calls={probe['tool_calls']}",
        f"resource_probe_elapsed_s={(probe.get('meta') or {}).get('elapsed_s')}",
        f"passed={passed}",
    ]
    (EVID / "decision-count.txt").write_text("\n".join(counts) + "\n", encoding="utf-8")

    print(f"tag={args.tag}")
    print(f"tool_calls={a3['tool_calls']} steps={a3['steps']} errors={a3['tool_errors']} "
          f"elapsed_s={meta.get('elapsed_s')} exit={meta.get('exit_code')}")
    print("sequence: " + " -> ".join(a3["sequence"]))
    print(f"docs={a3['docs_written']} read={a3['read_docs_count']} "
          f"validate={a3['validate_ok']}/{a3['validate_total']} "
          f"finish={a3['finish_ok']}/{a3['finish_status']}")
    print(f"exec_audit rows={a3['exec_audit_rows']} decisions={a3['decision_rows']} "
          f"verdicts={a3['decision_verdicts']} rules={a3['decision_rules']}")
    print(f"chain events={chain['total_events']} kinds={chain['kinds']} "
          f"ok={chain['chain_ok']} ingested={chain['ingested']}")
    print(f"resource deny rows={probe['default_resource_denies']} "
          f"calls={probe['tool_calls']} decisions={probe['decisions']}")
    print(f"resource tools exposed to model: {a3['session_has_resource_tools']}")
    print("")
    for name, ok in checks.items():
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    print("")
    print(f"VERDICT={'PASS' if passed else 'FAIL'}  evidence={out}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
