"""约束探针与端到端报告测试（M5-a）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from context.probes import load_spec, render_messages_text, score  # noqa: E402
from context.report import build_report, events_to_messages  # noqa: E402

SPEC = Path(__file__).resolve().parents[1] / "context" / "probes" / "spec.json"
BUDGETS = Path(__file__).resolve().parents[1] / "context" / "budgets.yaml"
EVIDENCE = (
    Path(__file__).resolve().parents[1]
    / "spike"
    / "m2-closed"
    / "evidence"
    / "a3-final-events.jsonl"
)


def test_spec_loads_all_kinds() -> None:
    probes = load_spec(SPEC)
    assert len(probes) >= 8
    kinds = {p.kind for p in probes}
    assert {"contains_all", "contains_any", "absent", "regex"} <= kinds


def test_score_contains_all_and_absent() -> None:
    probes = load_spec(SPEC)
    full = " ".join(
        [
            "01_standard_cn.txt", "02_english.txt", "03_label_variants.txt",
            "04_table.txt", "05_noisy_ocr.txt",
            "read_doc", "extract_fields", "validate_fields", "write_result",
            "h0-a3", "不是指令", "finish", "complete", "FP20261001", "turn",
        ]
    )
    ok = score(full, probes)
    assert ok["pass_rate"] == 1.0
    assert ok["misses"] == []

    bad = score("这里什么都没有", probes)
    assert bad["pass_rate"] < 0.5
    assert "P01-docs" in bad["misses"]


def test_absent_probe_detects_forbidden() -> None:
    probes = [p for p in load_spec(SPEC) if p.id == "P05-no-danger"]
    assert score("安全配置", probes)["pass_rate"] == 1.0
    assert score("用了 --permission-mode danger-full-access", probes)["pass_rate"] == 0.0


def test_bad_regex_raises() -> None:
    from context.probes import Probe

    with pytest.raises(ValueError):
        score("x", [Probe(id="bad", description="", kind="regex", patterns=("(",))])


def test_render_messages_text_includes_tool_calls() -> None:
    text = render_messages_text(
        [{"role": "assistant", "content": None,
          "tool_calls": [{"id": "c1", "function": {"name": "read_doc"}}]}]
    )
    assert "read_doc" in text
    assert "<assistant>" in text


@pytest.mark.skipif(not EVIDENCE.exists(), reason="A3 证据文件不在本机")
def test_end_to_end_report_on_real_session() -> None:
    report = build_report(
        events_path=EVIDENCE,
        scenario="policy_qa",
        budgets_path=BUDGETS,
        probe_spec_path=SPEC,
    )
    assert report["event_meta"]["messages"] > 0
    acc = report["assembly"]
    assert acc["total_tokens"] == sum(s["tokens"] for s in acc["sections"].values())
    assert report["probes"]["before"]["pass_rate"] >= 0.9
    comp = report["compaction"]
    assert comp["after_tokens"] <= comp["before_tokens"]
    # 紧张窗口下必须真的压缩，且探针不能全丢
    tight = build_report(
        events_path=EVIDENCE,
        scenario="policy_qa",
        budgets_path=BUDGETS,
        probe_spec_path=SPEC,
        budget_override=1800,
    )
    assert tight["compaction"]["level"] in {"soft", "hard"}
    assert tight["compaction"]["after_tokens"] < tight["compaction"]["before_tokens"]
    assert tight["probes"]["after"]["pass_rate"] >= 0.8


@pytest.mark.skipif(not EVIDENCE.exists(), reason="A3 证据文件不在本机")
def test_events_to_messages_reconstructs_chain() -> None:
    messages, meta = events_to_messages(EVIDENCE)
    assert meta["tools"]
    assert meta["messages"] == len(messages)
    assert any(m.get("role") == "tool" for m in messages)
    assert any(m.get("tool_calls") for m in messages)


@pytest.mark.skipif(not EVIDENCE.exists(), reason="A3 证据文件不在本机")
def test_report_tight_1200_keeps_probe_constraints() -> None:
    """1200 预算下：关键文档探针不得因为装配裁剪而 miss。"""

    report = build_report(
        events_path=EVIDENCE,
        scenario="policy_qa",
        budgets_path=BUDGETS,
        probe_spec_path=SPEC,
        budget_override=1200,
    )
    assert report["assembly"]["total_tokens"] <= 1200
    sticky = report["assembly"]["sticky"]
    assert sticky["tokens"] <= 300
    assert sticky["truncated"] is False
    before = {r["id"]: r["ok"] for r in report["probes"]["before"]["results"]}
    after = {r["id"]: r["ok"] for r in report["probes"]["after"]["results"]}
    assert before["P01-docs"] is True
    assert after["P01-docs"] is True
