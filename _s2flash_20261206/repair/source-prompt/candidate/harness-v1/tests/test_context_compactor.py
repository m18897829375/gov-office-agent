"""压缩器测试（M5-a）：触发、遮蔽、头尾保留、minimum_progress、单调性。"""

from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from context.assembler import HeuristicEstimator, estimate_messages  # noqa: E402
from context.compactor import (  # noqa: E402
    HeadTailKeep,
    Noop,
    ObservationMasking,
    Pipeline,
    Trigger,
)

EST = HeuristicEstimator()


def _history(n: int, chars: int = 120) -> list[dict]:
    msgs: list[dict] = [{"role": "user", "content": "任务：" + "甲" * chars}]
    for i in range(n):
        msgs.append({"role": "assistant", "content": None,
                     "tool_calls": [{"id": f"c{i}", "type": "function",
                                     "function": {"name": "read_doc", "arguments": "{}"}}]})
        msgs.append({"role": "tool", "tool_call_id": f"c{i}", "content": "乙" * chars})
    return msgs


def test_trigger_levels() -> None:
    trig = Trigger(soft=0.7, hard=0.9)
    assert trig.level(10, 100) == "ok"
    assert trig.level(70, 100) == "soft"
    assert trig.level(90, 100) == "hard"
    assert trig.level(10, 0) == "ok"


def test_noop_unchanged() -> None:
    msgs = _history(3)
    result = Noop().compact(msgs, 100, EST)
    assert result.messages == msgs
    assert result.report.before == result.report.after
    assert result.report.progress == 0.0


def test_masking_only_outside_window() -> None:
    msgs = _history(10)
    result = ObservationMasking(window=2).compact(msgs, 1000, EST)
    tools = [m for m in result.messages if m.get("role") == "tool"]
    assert tools[-1]["content"] == "乙" * 120
    assert tools[-2]["content"] == "乙" * 120
    assert tools[0]["content"] == "<MASKED>"
    # 配对字段与顺序不变
    assert [m.get("tool_call_id") for m in tools] == [f"c{i}" for i in range(10)]
    assert result.report.after < result.report.before
    assert result.report.notes["masked"] == 8


def test_head_tail_keeps_first_last_and_system() -> None:
    msgs = [{"role": "system", "content": "系统指令"}] + _history(10)
    result = HeadTailKeep(keep_first=2, keep_last=2).compact(msgs, 1000, EST)
    assert result.messages[0]["role"] == "system"
    assert result.messages[1]["role"] == "user"       # keep_first 内
    tombstones = [m for m in result.messages if "已省略" in str(m.get("content"))]
    assert len(tombstones) == 1
    assert result.report.notes["omitted"] > 0
    assert result.report.after < result.report.before


def test_orphan_tool_dropped_by_head_tail() -> None:
    msgs = _history(6)
    result = HeadTailKeep(keep_first=1, keep_last=2).compact(msgs, 1000, EST)
    live: set[str] = set()
    for msg in result.messages:
        for call in msg.get("tool_calls") or []:
            live.add(str(call["id"]))
    for msg in result.messages:
        if msg.get("role") == "tool":
            assert str(msg.get("tool_call_id")) in live


def test_minimum_progress_marks_no_progress_and_reverts() -> None:
    class TinyCompactor:
        name = "tiny"

        def compact(self, messages, budget_tokens, estimator=None):
            from context.compactor import CompactionReport, CompactionResult

            before = estimate_messages(messages, EST)
            after = before  # 一点没压
            return CompactionResult(
                messages=list(messages),
                report=CompactionReport(
                    compactor=self.name, level="soft", before=before, after=after, progress=0.0
                ),
            )

    msgs = _history(5)
    pipeline = Pipeline([TinyCompactor()], trigger=Trigger(soft=0.1, hard=0.9),
                        minimum_progress=0.1, revert_on_no_progress=True)
    result = pipeline.compact(msgs, 100, EST)
    assert result.report.no_progress is True
    assert result.report.reverted is True
    assert result.messages == msgs


def test_pipeline_ok_level_is_noop() -> None:
    msgs = _history(2)
    pipeline = Pipeline([ObservationMasking(window=0)], trigger=Trigger(soft=0.7, hard=0.9))
    result = pipeline.compact(msgs, 10_000, EST)
    assert result.report.level == "ok"
    assert result.messages == msgs


def test_pipeline_hard_trigger_applies_and_stays_monotonic() -> None:
    msgs = _history(20)
    before = estimate_messages(msgs, EST)
    pipeline = Pipeline(
        [ObservationMasking(window=3), HeadTailKeep(keep_first=2, keep_last=4)],
        trigger=Trigger(soft=0.7, hard=0.9),
        hard_fallback=HeadTailKeep(keep_first=1, keep_last=2),
    )
    result = pipeline.compact(msgs, int(before * 0.95), EST)
    assert result.report.level == "hard"
    assert result.report.after <= before
    assert result.report.no_progress is False


def test_compaction_is_monotonic_property() -> None:
    rng = random.Random(20261124)
    for _ in range(50):
        n = rng.randint(1, 12)
        msgs = _history(n, chars=rng.randint(10, 200))
        before = estimate_messages(msgs, EST)
        for compactor in (ObservationMasking(window=rng.randint(0, 4)),
                          HeadTailKeep(keep_first=rng.randint(0, 3),
                                       keep_last=rng.randint(0, 3))):
            result = compactor.compact(msgs, rng.randint(100, 4000), EST)
            assert result.report.after <= before, (compactor.name, n)
