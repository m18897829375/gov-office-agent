"""M2：外部层（DSH pre-execute 插件）审计摄入的测试。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest

from gov_harness.audit import AuditLog
from gov_harness.models import AuditKind, FakeClock


def _write_source(path: Path, records: list[dict]) -> Path:
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8"
    )
    return path


def _records() -> list[dict]:
    return [
        {"event": "plugin-mounted", "policy_ok": True},
        {
            "ts": "2026-11-23T23:00:00.000Z",
            "session_id": "s-1",
            "tool": "read",
            "call_id": "c-1",
            "verdict": "allow",
            "rule": "allow-read",
            "reason": "rule:allow-read",
            "exec_layer": "pre_execute",
            "args_digest": "sha256:" + "a" * 64,
            "code": None,
            "policy_fingerprint": "sha256:" + "b" * 64,
        },
        {
            "ts": "2026-11-23T23:00:01.000Z",
            "session_id": "s-1",
            "tool": "write",
            "call_id": "c-2",
            "verdict": "deny",
            "rule": "approve-write",
            "reason": "rule:approve-write",
            "exec_layer": "pre_execute",
            "args_digest": "sha256:" + "c" * 64,
            "code": "REQUIRES_APPROVAL_LAYER2",
            "policy_fingerprint": "sha256:" + "b" * 64,
        },
    ]


@pytest.fixture()
def clock() -> FakeClock:
    return FakeClock(datetime(2026, 11, 23, 23, 0, 0))


@pytest.fixture()
def audit(tmp_path: Path, clock: FakeClock) -> AuditLog:
    return AuditLog(tmp_path / "audit.jsonl", clock)


def test_import_maps_allow_and_deny(audit: AuditLog, tmp_path: Path) -> None:
    src = _write_source(tmp_path / "plugin.ndjson", _records())
    ingested = audit.import_external(src)
    assert ingested == 3  # 1 allow(decision) + 1 deny(decision + tool.failed)
    kinds = audit.kinds()
    assert kinds == ["decision.made", "decision.made", "tool.failed"]
    events = audit.events()
    assert events[0]["fields"]["verdict"] == "allow"
    assert events[0]["fields"]["exec_layer"] == "pre_execute"
    assert events[1]["fields"]["verdict"] == "deny"
    assert events[2]["fields"]["error_kind"] == "REQUIRES_APPROVAL_LAYER2"
    assert events[2]["fields"]["retryable"] is False
    assert events[2]["tool"] == "write"
    assert audit.verify_chain() == (True, None)


def test_import_is_idempotent(audit: AuditLog, tmp_path: Path) -> None:
    src = _write_source(tmp_path / "plugin.ndjson", _records())
    assert audit.import_external(src) == 3
    before = len(audit.events())
    assert audit.import_external(src) == 0, "同一源文件重复导入不得重复追加"
    assert len(audit.events()) == before
    assert audit.verify_chain() == (True, None)


def test_import_appends_to_existing_chain(audit: AuditLog, tmp_path: Path) -> None:
    audit.append(
        AuditKind.DECISION_MADE,
        task_id="t0",
        tool="lab.read_doc",
        verdict="allow",
        reason="rule:allow-read-doc",
        matched_rule="allow-read-doc",
        policy_fingerprint="sha256:" + "d" * 64,
        exec_layer="gateway",
    )
    src = _write_source(tmp_path / "plugin.ndjson", _records())
    audit.import_external(src, exec_layer="pre_execute", source_tag="e2e")
    assert audit.events()[0]["fields"]["exec_layer"] == "gateway"
    assert audit.events()[1]["fields"]["source"] == "e2e"
    ok, broken = audit.verify_chain()
    assert ok is True and broken is None


def test_import_rejects_invalid_line(audit: AuditLog, tmp_path: Path) -> None:
    src = tmp_path / "bad.ndjson"
    src.write_text(
        json.dumps({"tool": "read", "verdict": "allow", "rule": "allow-read", "reason": "x"}) + "\n"
        + "{not json}\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError) as excinfo:
        audit.import_external(src)
    assert "invalid JSON" in str(excinfo.value)
    # 已摄入的前一条保留，链仍自洽（可修源文件后重试；因源内容变了，幂等键不同）
    assert audit.verify_chain() == (True, None)
    assert len(audit.events()) == 1


def test_import_rejects_unknown_verdict(audit: AuditLog, tmp_path: Path) -> None:
    src = _write_source(
        tmp_path / "weird.ndjson",
        [{"tool": "read", "verdict": "maybe", "rule": "r", "reason": "x"}],
    )
    with pytest.raises(ValueError) as excinfo:
        audit.import_external(src)
    assert "invalid verdict" in str(excinfo.value)


def test_tamper_detection_after_import(audit: AuditLog, tmp_path: Path) -> None:
    src = _write_source(tmp_path / "plugin.ndjson", _records())
    audit.import_external(src)
    lines = audit.path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["fields"]["verdict"] = "deny"  # 把"放行"改成"拒绝"
    lines[0] = json.dumps(tampered, ensure_ascii=False, sort_keys=True)
    audit.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok, broken = audit.verify_chain()
    assert ok is False
    assert broken == 1


def test_require_approval_keeps_policy_verdict(audit: AuditLog, tmp_path: Path) -> None:
    src = _write_source(
        tmp_path / "ra.ndjson",
        [
            {
                "session_id": "s-9",
                "tool": "lab.write_record",
                "call_id": "c-9",
                "verdict": "require_approval",
                "rule": "approve-write-record",
                "reason": "rule:approve-write-record",
                "policy_fingerprint": "sha256:" + "e" * 64,
                "args_digest": "sha256:" + "f" * 64,
            }
        ],
    )
    assert audit.import_external(src) == 1
    event = audit.events()[0]
    assert event["fields"]["verdict"] == "require_approval"
    assert event["fields"]["matched_rule"] == "approve-write-record"
    assert event["kind"] == "decision.made"


def test_enforced_deny_records_tool_failed(audit: AuditLog, tmp_path: Path) -> None:
    """L1 把 require_approval 按 deny 执行时，审计必须同时留下 tool.failed。"""
    src = _write_source(
        tmp_path / "enf.ndjson",
        [
            {
                "session_id": "s-enf",
                "tool": "write",
                "call_id": "c-enf",
                "verdict": "require_approval",
                "enforcement": "deny",
                "rule": "approve-write",
                "reason": "rule:approve-write",
                "code": "REQUIRES_APPROVAL_LAYER2",
                "policy_fingerprint": "sha256:" + "1" * 64,
                "args_digest": "sha256:" + "2" * 64,
            }
        ],
    )
    assert audit.import_external(src) == 2
    assert audit.kinds() == ["decision.made", "tool.failed"]
    assert audit.events()[0]["fields"]["verdict"] == "require_approval"
    assert audit.events()[1]["fields"]["error_kind"] == "REQUIRES_APPROVAL_LAYER2"
