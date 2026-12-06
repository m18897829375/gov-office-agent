"""T42 tests: DSH MCP path routed through the Python control plane."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from controlplane import lab_gateway_server as server
from controlplane.lab_gateway import ALL_TOOLS, ControlPlane, idempotency_digest

DOC = "01_standard_cn.txt"


@pytest.fixture()
def cp(tmp_path: Path) -> ControlPlane:
    return ControlPlane(root=tmp_path / "cp", task_id="task-test")


def _prepare(cp: ControlPlane, doc: str = DOC) -> dict:
    cp.call("start_batch", {"batch_id": "b-test"})
    cp.lab.read_doc(doc)
    fields = cp.lab.extract_fields(doc)
    cp.lab.validate_fields(doc, fields)
    return fields


# 1 -------------------------------------------------------------------------
def test_tool_surface_matches_lab() -> None:
    expected = {
        "read_doc",
        "read_doc_chunk",
        "search_docs",
        "list_docs",
        "list_doc_sections",
        "extract_fields",
        "validate_fields",
        "plan_batch",
        "process_document",
        "write_result",
        "start_batch",
        "finish",
    }
    assert set(ALL_TOOLS) == expected
    for name in expected:
        assert callable(getattr(server, name))


# 2 -------------------------------------------------------------------------
def test_read_passthrough_does_not_touch_journal(cp: ControlPlane) -> None:
    server._CP = cp
    before = cp.journal_seq()
    out = server.read_doc(DOC)
    assert isinstance(out, str) and out
    server.list_docs()
    assert cp.journal_seq() == before


# 3 -------------------------------------------------------------------------
def test_idempotency_digest_is_stable_and_arg_sensitive() -> None:
    a = idempotency_digest("lab.write_result", {"doc_id": DOC, "fields": {"x": 1}})
    b = idempotency_digest("lab.write_result", {"fields": {"x": 1}, "doc_id": DOC})
    c = idempotency_digest("lab.write_result", {"doc_id": DOC, "fields": {"x": 2}})
    assert a == b
    assert a != c


# 4 -------------------------------------------------------------------------
def test_same_write_twice_is_deduped(cp: ControlPlane) -> None:
    fields = _prepare(cp)
    first = cp.call("write_result", {"doc_id": DOC, "fields": fields})
    second = cp.call("write_result", {"doc_id": DOC, "fields": fields})
    assert first["ok"] is True and first["dedup_hit"] is False
    assert second["ok"] is True and second["dedup_hit"] is True
    assert first["receipt"] == second["receipt"]
    assert len(cp.lab.STATE["results"]) == 1
    writes = [json.loads(line) for line in (cp.root / "lab_state.tool_calls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len([w for w in writes if w["tool"] == "write_result"]) == 1, "side effect must happen once"


# 5 -------------------------------------------------------------------------
def test_verify_failure_blocks_write_and_compensates(cp: ControlPlane) -> None:
    # write_result before start_batch -> lab guard rejects -> verify fails -> no commit
    out = cp.call("write_result", {"doc_id": DOC, "fields": {"a": 1}})
    assert out["ok"] is False
    assert cp.lab.STATE["results"] == {}
    kinds = [e["kind"] for e in cp.audit.events()]
    assert "verify.failed" in kinds
    assert "compensation.applied" in kinds


# 6 -------------------------------------------------------------------------
def test_compensate_removes_write(cp: ControlPlane) -> None:
    fields = _prepare(cp)
    out = cp.call("write_result", {"doc_id": DOC, "fields": fields})
    assert out["ok"] is True and DOC in cp.lab.STATE["results"]
    undone = cp.undo("write_result", {"doc_id": DOC})
    assert undone["ok"] is True
    assert DOC not in cp.lab.STATE["results"]


# 7 -------------------------------------------------------------------------
def test_start_batch_dedup(cp: ControlPlane) -> None:
    first = cp.call("start_batch", {"batch_id": "b1"})
    second = cp.call("start_batch", {"batch_id": "b1"})
    assert first["ok"] is True and first["dedup_hit"] is False
    assert second["ok"] is True and second["dedup_hit"] is True


# 8 -------------------------------------------------------------------------
def test_finish_failure_is_reported_not_raised(cp: ControlPlane) -> None:
    _prepare(cp)  # only one of five docs written
    out = cp.call("finish", {"status": "complete"})
    assert out["ok"] is False
    assert "pending_docs" in out or "error" in out


# 9 -------------------------------------------------------------------------
def test_journal_records_begin_and_commit(cp: ControlPlane) -> None:
    fields = _prepare(cp)
    cp.call("write_result", {"doc_id": DOC, "fields": fields})
    phases = [e.phase.value if hasattr(e, "phase") else e["phase"] for e in cp.journal.entries(cp.task_id)]
    assert "begin" in phases and "commit" in phases


# 10 ------------------------------------------------------------------------
def test_audit_chain_valid(cp: ControlPlane) -> None:
    fields = _prepare(cp)
    cp.call("write_result", {"doc_id": DOC, "fields": fields})
    ok, bad = cp.audit.verify_chain()
    assert ok is True and bad is None


# 11 ------------------------------------------------------------------------
def test_trajectory_record_has_required_fields(cp: ControlPlane) -> None:
    fields = _prepare(cp)
    cp.call("write_result", {"doc_id": DOC, "fields": fields})
    row = json.loads((cp.root / "trajectory.jsonl").read_text(encoding="utf-8").splitlines()[0])
    required = {
        "task_id",
        "session_id",
        "step",
        "tool",
        "protocol",
        "args_digest",
        "result_digest",
        "verdict",
        "approval_id",
        "latency_ms",
        "tokens",
        "dedup_hit",
        "error_kind",
        "model_id",
        "prompt_fingerprint",
        "policy_fingerprint",
    }
    assert required <= set(row)
    assert row["side_effect"] == "write"


# 12 ------------------------------------------------------------------------
def test_policy_denies_unregistered_tool(cp: ControlPlane) -> None:
    from gov_harness.gateway import InvokeContext

    ctx = InvokeContext(task_id=cp.task_id, step=1, session_id="t", subject=cp.subject)
    result = cp.gateway.invoke("lab.unknown_tool", {}, ctx)
    assert result.ok is False
    assert result.verdict.value == "deny"


# 13 ------------------------------------------------------------------------
def test_restart_sees_persisted_state(cp: ControlPlane, tmp_path: Path) -> None:
    fields = _prepare(cp)
    cp.call("write_result", {"doc_id": DOC, "fields": fields})
    again = ControlPlane(root=tmp_path / "cp", task_id="task-test")
    out = again.call("write_result", {"doc_id": DOC, "fields": fields})
    assert out["ok"] is True and out["dedup_hit"] is True

# 14 ------------------------------------------------------------------------
def test_plan_batch_accepts_dict(cp: ControlPlane) -> None:
    plan = {"batch_id": "b-plan", "documents": {DOC: {}}}
    out = server.plan_batch(plan=plan)
    assert isinstance(out, dict)


# 15 ------------------------------------------------------------------------
def test_start_batch_serializes_list_plan(cp: ControlPlane) -> None:
    # A list plan is serialized (not raised); the lab chain rejects it as plan_invalid.
    server._CP = cp
    out = server.start_batch(batch_id="b-list", plan=[{"doc_id": DOC}])
    assert isinstance(out, dict)
    assert out.get("ok") is False and out.get("code") == "plan_invalid"


# 16 ------------------------------------------------------------------------
def test_finish_verify_reports_pending(cp: ControlPlane) -> None:
    _prepare(cp)  # one of five docs written
    out = cp.call("finish", {"status": "complete"})
    assert out["ok"] is False
    assert out["reason"] and "pending" in out["reason"], out["reason"]
    assert "02_english.txt" in out["reason"], out["reason"]
    kinds = [e["kind"] for e in cp.audit.events()]
    assert "verify.failed" in kinds


# 17 ------------------------------------------------------------------------
def test_relative_root_resolves_against_cwd(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    cp = ControlPlane(root="rel-state", task_id="task-rel")
    assert cp.root.is_absolute()
    assert cp.root == (tmp_path / "rel-state").resolve()

# 18 ------------------------------------------------------------------------
def test_verify_failed_audit_carries_reason_and_pending(cp: ControlPlane) -> None:
    _prepare(cp)  # one of five docs written
    out = cp.call("finish", {"status": "complete"})
    assert out["ok"] is False
    events = [e for e in cp.audit.events() if e["kind"] == "verify.failed"]
    assert events, "expected a verify.failed audit event"
    fields = events[-1]["fields"]
    assert fields.get("reason"), fields
    assert "finish_incomplete" in fields["reason"], fields["reason"]
    assert "02_english.txt" in (fields.get("pending_docs") or []), fields


# 19 ------------------------------------------------------------------------
def test_verify_failed_audit_carries_reason_for_readback_mismatch(cp: ControlPlane) -> None:
    fields = _prepare(cp)
    _spec, adapter = cp.registry.get("lab.write_result")
    adapter.readback = lambda args: {"doc_id": args["doc_id"], "fields": {"tampered": True}}  # type: ignore[method-assign]
    out = cp.call("write_result", {"doc_id": DOC, "fields": fields})
    assert out["ok"] is False
    events = [e for e in cp.audit.events() if e["kind"] == "verify.failed"]
    assert events, "expected a verify.failed audit event"
    audit_fields = events[-1]["fields"]
    assert audit_fields.get("reason"), audit_fields
    assert "receipt_mismatch" in audit_fields["reason"], audit_fields["reason"]
