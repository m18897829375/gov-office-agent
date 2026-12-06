"""审计哈希链测试（G 子系统）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gov_harness.audit import AuditChainError, AuditLog
from gov_harness.models import AuditKind


def append_decision(audit: AuditLog, task_id: str = "task-1", n: int = 1) -> None:
    audit.append(
        AuditKind.DECISION_MADE,
        task_id=task_id,
        tool="lab.read_doc",
        verdict="allow",
        reason=f"rule:{n}",
        matched_rule="allow-read-doc",
        policy_fingerprint="sha256:policy",
    )


def test_append_increments_seq_and_links_hash(rt) -> None:
    append_decision(rt.audit, n=1)
    first = rt.audit.events()[-1]
    append_decision(rt.audit, n=2)
    second = rt.audit.events()[-1]
    assert first["seq"] == 1
    assert second["seq"] == 2
    assert second["prev_hash"] == first["hash"]
    assert second["hash"] != first["hash"]


def test_verify_chain_ok(rt) -> None:
    append_decision(rt.audit)
    append_decision(rt.audit, n=2)
    assert rt.audit.verify_chain() == (True, None)


def test_empty_chain_is_ok(tmp_path: Path, clock) -> None:
    audit = AuditLog(tmp_path / "empty.jsonl", clock)
    assert audit.verify_chain() == (True, None)
    assert audit.events() == []


def _rewrite_line(path: Path, index: int, mutate) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[index])
    mutate(record)
    lines[index] = json.dumps(record, ensure_ascii=False, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_tampered_field_detected_at_first_break(rt) -> None:
    for n in range(1, 5):
        append_decision(rt.audit, n=n)
    path = rt.audit.path

    def mutate(record: dict) -> None:
        record["fields"]["reason"] = "tampered"

    _rewrite_line(path, 2, mutate)
    ok, broken = rt.audit.verify_chain()
    assert ok is False
    assert broken == 3


def test_tampered_hash_detected(rt) -> None:
    append_decision(rt.audit)
    path = rt.audit.path

    def mutate(record: dict) -> None:
        record["hash"] = "sha256:deadbeef"

    _rewrite_line(path, 0, mutate)
    ok, broken = rt.audit.verify_chain()
    assert ok is False
    assert broken == 1


def test_sequence_gap_detected(rt) -> None:
    append_decision(rt.audit)
    append_decision(rt.audit, n=2)
    path = rt.audit.path
    lines = path.read_text(encoding="utf-8").splitlines()
    record = json.loads(lines[1])
    record["seq"] = 7
    lines[1] = json.dumps(record, ensure_ascii=False, sort_keys=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    ok, broken = rt.audit.verify_chain()
    assert ok is False
    assert broken == 7


def test_restart_continues_chain(rt, clock) -> None:
    append_decision(rt.audit)
    reopened = AuditLog(rt.audit.path, clock, rt.store)
    assert reopened.seq == 1
    append_decision(reopened, n=2)
    assert reopened.seq == 2
    assert reopened.verify_chain() == (True, None)


def test_reopening_tampered_chain_fails_fast(rt, clock) -> None:
    append_decision(rt.audit)
    _rewrite_line(rt.audit.path, 0, lambda record: record["fields"].update(reason="x"))
    with pytest.raises(AuditChainError):
        AuditLog(rt.audit.path, clock, rt.store)


def test_missing_required_field_rejected(rt) -> None:
    with pytest.raises(ValueError):
        rt.audit.append(AuditKind.DECISION_MADE, task_id="t", tool="x", verdict="allow")


def test_query_filters_by_kind_and_tool(rt) -> None:
    append_decision(rt.audit, task_id="t1")
    rt.audit.append(
        AuditKind.TOOL_FAILED,
        task_id="t1",
        tool="lab.search_docs",
        tool_call_id="tc-1",
        error_kind="timeout",
        retryable=True,
        attempt=1,
    )
    assert [e["kind"] for e in rt.audit.query(kind=AuditKind.DECISION_MADE)] == ["decision.made"]
    assert [e["kind"] for e in rt.audit.query(tool="lab.search_docs")] == ["tool.failed"]
    assert len(rt.audit.query(task_id="t1")) == 2


def test_kinds_helper(rt) -> None:
    append_decision(rt.audit)
    assert rt.audit.kinds() == ["decision.made"]
    assert rt.audit.kinds(task_id="other") == []


def test_export_jsonl_and_json(rt, tmp_path: Path) -> None:
    append_decision(rt.audit)
    jsonl = rt.audit.export(tmp_path / "out.jsonl", "jsonl")
    as_json = rt.audit.export(tmp_path / "out.json", "json")
    assert jsonl.read_text(encoding="utf-8").count("\n") == 1
    assert len(json.loads(as_json.read_text(encoding="utf-8"))) == 1
    with pytest.raises(ValueError):
        rt.audit.export(tmp_path / "out.csv", "csv")


def test_audit_index_mirrored_into_sqlite(rt) -> None:
    for n in range(1, 4):
        append_decision(rt.audit, n=n)
    assert rt.store.audit_index_count() == 3
