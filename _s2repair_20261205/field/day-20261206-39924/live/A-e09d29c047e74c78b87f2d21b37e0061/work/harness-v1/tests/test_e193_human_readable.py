# -*- coding: utf-8 -*-
"""E193：S1/S3 产物正文人类可读（`content` = markdown，结构化 JSON 只在 `output`）。

不依赖 eval-v1：S3 渲染是纯函数；S1 的逐字核验用 `norm`（eval-v1 缺失时用等价
空白归一化替代，测试内 monkeypatch，不写任何外部目录）。
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest

from scenarios import validators
from scenarios.business_tools import DraftWriteAdapter, _structured_json

S3_JSON = {
    "topics": [{"text": "重点项目推进"}],
    "decisions": [{"text": "同意按季度调度"}],
    "action_items": [{"task": "形成季度台账", "owner": "张三", "deadline": "2026-12-31"}],
    "attendees": ["张三", "李四"],
}
S3_INPUT = {
    "meeting_title": "重点项目推进专题会",
    "meeting_time": "2026-03-05 09:00",
    "meeting_place": "三楼会议室",
    "host": "王五",
    "attendees": [{"name": "张三"}, {"name": "李四"}],
    "transcript": "……",
}
S1_JSON = {
    "refused": False,
    "answer": "申请人应当在 7 个工作日内提交材料。",
    "citations": [
        {"doc_id": "d1", "article": "第八条", "quote": "应当在七个工作日内提交材料"}
    ],
    "refusal_reason": None,
}
S1_INPUT = {
    "question": "多久提交材料？",
    "documents": [{"doc_id": "d1", "title": "办法", "text": "第八条 应当在七个工作日内提交材料。"}],
}


class _FakeReview:
    def __init__(self, scenario_key: str, input_data: dict) -> None:
        self._scenario = scenario_key
        self._input = input_data

    def get_task(self, task_id: str, actor, *, include_content: bool = False):
        return {
            "id": task_id,
            "scenario_key": self._scenario,
            "input": self._input,
            "state": "draft",
            "current_revision": 1,
        }


def _adapter(scenario_key: str, input_data: dict) -> DraftWriteAdapter:
    adapter = DraftWriteAdapter("biz.draft.write", _FakeReview(scenario_key, input_data), None, ".")
    # `_task_view` 依赖执行时主体（`execute()` 里由 InvokeContext 赋值）；单测直接给一个
    adapter._subject = SimpleNamespace(user_id="clerk-01")  # type: ignore[assignment]
    return adapter


def test_s3_json_content_is_rendered_as_markdown() -> None:
    adapter = _adapter("S3", S3_INPUT)
    content, output = adapter._humanize("task-0001", __import__("json").dumps(S3_JSON, ensure_ascii=False), None)
    assert content.lstrip().startswith("#"), content[:80]
    assert '{"' not in content
    assert "三、待办事项" in content
    assert output["decisions"][0]["text"] == "同意按季度调度"


def test_s1_json_content_becomes_answer_md(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(validators, "norm", lambda text: re.sub(r"\s+", "", str(text or "")).lower())
    adapter = _adapter("S1", S1_INPUT)
    content, output = adapter._humanize("task-0001", __import__("json").dumps(S1_JSON, ensure_ascii=False), None)
    assert content.lstrip().startswith("#"), content[:80]
    assert '{"' not in content
    assert "依据：" in content
    assert output["citations"][0]["article"] == "第八条"


def test_markdown_content_is_left_untouched() -> None:
    adapter = _adapter("S3", S3_INPUT)
    body = "# 会议纪要\n\n一、议题\n1. 重点项目推进"
    content, output = adapter._humanize("task-0001", body, {"marker": 1})
    assert content == body
    assert output == {"marker": 1}


def test_structured_json_detection_is_scenario_scoped() -> None:
    assert _structured_json('{"answer": "x", "citations": []}', "S1") is not None
    assert _structured_json('{"topics": []}', "S1") is None
    assert _structured_json("# 标题\n\n正文", "S3") is None
    assert _structured_json('```json\n{"decisions": []}\n```', "S3") is not None

