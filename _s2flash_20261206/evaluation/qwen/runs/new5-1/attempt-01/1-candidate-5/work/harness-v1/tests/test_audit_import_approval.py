"""M2-b：审批层（DSH approval answerer 插件）审计摄入的测试。

L2 插件写的 NDJSON 与 L1 同构，但 `exec_layer` 必须是 `approval`，
且"拒绝类"记录经 `import_external()` 后要落成 `decision.made` + `tool.failed`，
`error_kind` 取记录里的 `code`（timeout / args_unknown / no_human_approver / policy_unavailable）。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from gov_harness.audit import AuditLog
from gov_harness.models import AuditKind, FakeClock


def _write(path: Path, records: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    return path


def _record(
    *,
    call_id: str = "c-1",
    tool: str = "pwsh",
    verdict: str = "allow",
    resolution: str = "approve",
    reason: str = "rule:allow-read",
    rule: str = "allow-read",
    code: str | None = None,
    enforcement: str = "allow",
    exec_layer: str = "approval",
) -> dict:
    return {
        "ts": "2026-11-23T23:10:00.000Z",
        "session_id": "s-1",
        "call_id": call_id,
        "tool": tool,
        "verdict": verdict,
        "enforcement": enforcement,
        "resolution": resolution,
        "reason": reason,
        "rule": rule,
        "exec_layer": exec_layer,
        "code": code,
        "latency_ms": 3,
        "args_digest": "sha256:" + "d" * 64,
        "policy_fingerprint": "sha256:" + "e" * 64,
    }


@pytest.fixture()
def audit(tmp_path: Path) -> AuditLog:
    return AuditLog(tmp_path / "audit.jsonl", FakeClock(datetime(2026, 11, 23, 23, 10, 0)))


def test_mounted_event_is_skipped(tmp_path: Path, audit: AuditLog) -> None:
    src = _write(tmp_path / "a.ndjson", [{"event": "plugin-mounted", "policy_ok": True}])
    assert audit.import_external(src, exec_layer="approval") == 0
    assert audit.events() == []


def test_approve_records_one_decision(tmp_path: Path, audit: AuditLog) -> None:
    src = _write(tmp_path / "a.ndjson", [_record()])
    assert audit.import_external(src, exec_layer="approval") == 1
    assert audit.kinds() == ["decision.made"]


def test_reject_records_decision_plus_tool_failed(tmp_path: Path, audit: AuditLog) -> None:
    rec = _record(verdict="deny", resolution="reject", reason="policy_denied", rule="deny-secret", code="policy_denied", enforcement="deny")
    src = _write(tmp_path / "a.ndjson", [rec])
    assert audit.import_external(src, exec_layer="approval") == 2
    assert audit.kinds() == ["decision.made", "tool.failed"]


def test_timeout_reject_maps_error_kind_timeout(tmp_path: Path, audit: AuditLog) -> None:
    rec = _record(verdict="deny", resolution="reject", reason="timeout", rule="timeout", code="timeout", enforcement="deny")
    src = _write(tmp_path / "a.ndjson", [rec])
    audit.import_external(src, exec_layer="approval")
    failed = [e for e in audit.events() if e["kind"] == AuditKind.TOOL_FAILED.value]
    assert len(failed) == 1
    assert failed[0]["fields"]["error_kind"] == "timeout"


def test_args_unknown_maps_error_kind(tmp_path: Path, audit: AuditLog) -> None:
    rec = _record(verdict="deny", resolution="reject", reason="args_unknown", rule="registry:miss", code="args_unknown", enforcement="deny")
    src = _write(tmp_path / "a.ndjson", [rec])
    audit.import_external(src, exec_layer="approval")
    failed = [e for e in audit.events() if e["kind"] == AuditKind.TOOL_FAILED.value]
    assert failed[0]["fields"]["error_kind"] == "args_unknown"


def test_no_human_approver_maps_error_kind(tmp_path: Path, audit: AuditLog) -> None:
    rec = _record(verdict="require_approval", resolution="reject", reason="no_human_approver", rule="approve-write", code="no_human_approver", enforcement="deny")
    src = _write(tmp_path / "a.ndjson", [rec])
    audit.import_external(src, exec_layer="approval")
    failed = [e for e in audit.events() if e["kind"] == AuditKind.TOOL_FAILED.value]
    assert failed[0]["fields"]["error_kind"] == "no_human_approver"


def test_exec_layer_is_approval_on_both_kinds(tmp_path: Path, audit: AuditLog) -> None:
    rec = _record(verdict="deny", resolution="reject", code="policy_denied", enforcement="deny")
    src = _write(tmp_path / "a.ndjson", [_record(), rec])
    audit.import_external(src, exec_layer="approval")
    assert {e["fields"]["exec_layer"] for e in audit.events()} == {"approval"}


def test_source_tag_is_propagated(tmp_path: Path, audit: AuditLog) -> None:
    src = _write(tmp_path / "a.ndjson", [_record()])
    audit.import_external(src, exec_layer="approval", source_tag="l2-approval")
    assert audit.events()[0]["fields"]["source"] == "l2-approval"


def test_chain_verifies_after_import(tmp_path: Path, audit: AuditLog) -> None:
    recs = [
        _record(call_id="c-1"),
        _record(call_id="c-2", verdict="deny", resolution="reject", code="policy_denied", enforcement="deny"),
        _record(call_id="c-3"),
    ]
    src = _write(tmp_path / "a.ndjson", recs)
    audit.import_external(src, exec_layer="approval")
    ok, broken = audit.verify_chain()
    assert ok is True
    assert broken is None


def test_reimport_same_file_is_idempotent(tmp_path: Path, audit: AuditLog) -> None:
    src = _write(tmp_path / "a.ndjson", [_record()])
    first = audit.import_external(src, exec_layer="approval")
    second = audit.import_external(src, exec_layer="approval")
    assert first == 1
    assert second == 0
    assert len(audit.events()) == 1


def test_invalid_json_raises_with_line_number(tmp_path: Path, audit: AuditLog) -> None:
    p = tmp_path / "bad.ndjson"
    p.write_text('{"verdict":"allow"}\n{not json}\n', encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        audit.import_external(p, exec_layer="approval")
    assert "line 2" in str(excinfo.value)


def test_non_object_line_raises(tmp_path: Path, audit: AuditLog) -> None:
    p = tmp_path / "bad.ndjson"
    p.write_text("[]\n", encoding="utf-8")
    with pytest.raises(ValueError) as excinfo:
        audit.import_external(p, exec_layer="approval")
    assert "not an object" in str(excinfo.value)


def test_invalid_verdict_raises(tmp_path: Path, audit: AuditLog) -> None:
    src = _write(tmp_path / "a.ndjson", [{"verdict": "maybe", "tool": "t"}])
    with pytest.raises(ValueError) as excinfo:
        audit.import_external(src, exec_layer="approval")
    assert "invalid verdict" in str(excinfo.value)
