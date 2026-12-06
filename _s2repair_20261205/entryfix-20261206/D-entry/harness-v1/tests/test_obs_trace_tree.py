"""观测树测试：计数、审计 join、mismatch、渲染。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
if str(HARNESS_ROOT) not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT))

from obs.trace_tree import (  # noqa: E402
    TraceTreeError,
    build_tree,
    render_markdown,
    summarize,
)


def _write_ndjson(path: Path, rows: list[dict]) -> Path:
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


def _basic_events() -> list[dict]:
    return [
        {"type": "session", "sessionId": "s-test", "cwd": "C:/w"},
        {"type": "status", "phase": "turn_start", "turn": 1},
        {"type": "status", "phase": "step_start", "turn": 1, "step": 1},
        {"type": "tool_call", "callId": "c1", "tool": "read", "input": {"p": "a"}},
        {"type": "tool_result", "callId": "c1", "status": "completed", "result": "ok"},
        {"type": "status", "phase": "step_start", "turn": 1, "step": 2},
        {"type": "tool_call", "callId": "c2", "tool": "read", "input": {"p": "b"}},
        {"type": "tool_result", "callId": "c2", "status": "error", "result": "boom"},
        {"type": "text", "text": "done"},
        {"type": "final", "reason": {"kind": "completed"}, "text": "final answer"},
    ]


def test_build_tree_counts_and_structure(tmp_path: Path) -> None:
    ev = _write_ndjson(tmp_path / "events.jsonl", _basic_events())
    tree = build_tree(ev)
    assert tree["session_id"] == "s-test"
    assert tree["counts"]["tool_call"] == 2
    assert tree["tool_nodes"] == 2
    assert tree["mismatch"] == []
    assert tree["audit_joined"] is False
    assert tree["timestamps_available"] is False
    assert tree["trajectory_joined"] is False
    s = summarize(tree)
    assert s["turns"] == 1 and s["steps"] == 2 and s["tools"] == 2
    assert s["tool_errors"] == 1


def test_audit_join_by_call_id(tmp_path: Path) -> None:
    ev = _write_ndjson(tmp_path / "events.jsonl", _basic_events())
    audit = _write_ndjson(
        tmp_path / "audit.ndjson",
        [
            {"event": "plugin-mounted", "pid": 1},
            {"call_id": "c1", "verdict": "allow", "rule": "r1"},
            {"call_id": "c2", "verdict": "deny", "rule": "r2"},
        ],
    )
    tree = build_tree(ev, audit)
    assert tree["audit_joined"] is True
    assert tree["audit_joined_count"] == 2
    verdicts = summarize(tree)["by_verdict"]
    assert verdicts == {"allow": 1, "deny": 1}
    md = render_markdown(tree)
    assert "审计 join" in md and "r2" in md


def test_mismatch_when_result_missing(tmp_path: Path) -> None:
    events = _basic_events()
    events = [e for e in events if not (e.get("type") == "tool_result" and e.get("callId") == "c2")]
    ev = _write_ndjson(tmp_path / "events.jsonl", events)
    tree = build_tree(ev)
    assert tree["mismatch"], "缺少 tool_result 时必须有 mismatch"
    assert any("tool_call=2 != tool_result=1" in m for m in tree["mismatch"])


def test_orphan_result_marked(tmp_path: Path) -> None:
    events = [e for e in _basic_events() if not (e.get("type") == "tool_call" and e.get("callId") == "c2")]
    ev = _write_ndjson(tmp_path / "events.jsonl", events)
    tree = build_tree(ev)
    assert any(m.startswith("orphan_results") for m in tree["mismatch"])


def test_missing_file_raises(tmp_path: Path) -> None:
    with pytest.raises(TraceTreeError):
        build_tree(tmp_path / "nope.jsonl")


def test_invalid_json_raises(tmp_path: Path) -> None:
    p = tmp_path / "bad.jsonl"
    p.write_text("{not json}\n", encoding="utf-8")
    with pytest.raises(TraceTreeError):
        build_tree(p)


# ---------------------------------------------------------------------------
# session 耗时回填（T26 补：session JSONL 带 time，可算 duration）
# ---------------------------------------------------------------------------


def _session_rows(*specs: tuple[str, int, int]) -> list[dict]:
    rows: list[dict] = [{"type": "session", "version": 4, "id": "s-ts"}]
    for call_id, start, end in specs:
        rows.append({"type": "tool/call", "time": start, "data": {"callId": call_id, "name": "read"}})
        rows.append(
            {
                "type": "tool/result",
                "time": end,
                "data": {"message": {"role": "tool", "toolCallId": call_id, "content": []}},
            }
        )
    return rows


def _events_two_calls(path: Path) -> Path:
    rows = _basic_events()
    ev = _write_ndjson(path, rows)
    return ev


def test_session_durations_and_percentiles(tmp_path: Path) -> None:
    ev = _events_two_calls(tmp_path / "events.jsonl")
    sess = _write_ndjson(tmp_path / "session.jsonl", _session_rows(("c1", 1000, 1050), ("c2", 2000, 2100)))
    tree = build_tree(ev, session_path=sess)
    assert tree["timestamps_available"] is True
    assert tree["session_joined"] is True
    assert tree["durations_ms"] == [50.0, 100.0]
    assert tree["duration_p50_ms"] == 50.0
    assert tree["duration_p95_ms"] == 100.0
    nodes = {n["call_id"]: n for t in tree["turns"] for s in t["steps"] for n in s["tools"]}
    assert nodes["c1"]["ts_start"] == 1000 and nodes["c1"]["ts_end"] == 1050
    assert nodes["c1"]["duration_ms"] == 50
    assert nodes["c2"]["duration_ms"] == 100
    assert tree["invalid_durations"] == []
    md = render_markdown(tree)
    assert "p50" in md and "50" in md


def test_no_session_keeps_duration_null(tmp_path: Path) -> None:
    ev = _events_two_calls(tmp_path / "events.jsonl")
    tree = build_tree(ev)
    assert tree["timestamps_available"] is False
    assert tree["session_joined"] is False
    assert tree["durations_ms"] == []
    assert tree["duration_p50_ms"] is None
    nodes = [n for t in tree["turns"] for s in t["steps"] for n in s["tools"]]
    assert all(n["duration_ms"] is None and n["ts_start"] is None for n in nodes)
    assert summarize(tree)["duration_p95_ms"] is None


def test_out_of_order_timestamps_marked_invalid(tmp_path: Path) -> None:
    ev = _events_two_calls(tmp_path / "events.jsonl")
    sess = _write_ndjson(tmp_path / "session.jsonl", _session_rows(("c1", 2000, 1000), ("c2", 3000, 3010)))
    tree = build_tree(ev, session_path=sess)
    assert tree["invalid_durations"] == ["c1"]
    nodes = {n["call_id"]: n for t in tree["turns"] for s in t["steps"] for n in s["tools"]}
    assert nodes["c1"]["invalid_duration"] is True
    assert nodes["c1"]["duration_ms"] is None
    assert nodes["c2"]["duration_ms"] == 10
    # 只有一条合法耗时，分位基于它
    assert tree["durations_ms"] == [10.0]
    assert tree["duration_p50_ms"] == 10.0
