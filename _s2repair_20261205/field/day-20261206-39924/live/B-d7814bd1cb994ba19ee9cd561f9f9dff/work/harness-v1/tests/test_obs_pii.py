"""G5 日志合规：obs 层 PII 脱敏 + "正文不落盘"的回归测试。

覆盖三条断言：

1. 值层脱敏（身份证/手机/固话/邮箱/API key）在**字符串层面**就该消失；
2. 键层脱敏（姓名/联系人/电话）按键屏蔽整值，技术键（`tool_name` 等）不受影响；
3. 落盘链路（`ObsStore` 三个写入口 + `ingest` 的 DSH `tool_result`）里
   **既没有 PII 原文，也没有工具返回的正文**——只有 `result_shape` 这种形状摘要。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from obs.ingest import main as ingest_main  # noqa: E402
from obs.pii import (  # noqa: E402
    MASK,
    describe_value,
    pii_find,
    pii_key_is_sensitive,
    scrub_attrs,
    scrub_text,
)
from obs.store import ObsStore  # noqa: E402

ID_CARD = "11010519491231002X"
MOBILE = "13812345678"
LANDLINE = "0871-12345678"
MAIL = "zhangsan@example.com"


# ---------------------------------------------------------------------------
# 1. 值层脱敏
# ---------------------------------------------------------------------------


def test_scrub_text_masks_id_card_phone_landline_email() -> None:
    text = f"联系人 13812345678，身份证 {ID_CARD}，邮箱 {MAIL}，固话 {LANDLINE}"
    out, hits = scrub_text(text)

    assert ID_CARD not in out
    assert MOBILE not in out
    assert MAIL not in out
    assert LANDLINE not in out
    assert out.count(MASK) == 4
    assert hits == {"id_card": 1, "phone": 1, "landline": 1, "email": 1}
    # 检测器与脱敏器同源：已经脱敏的文本不该再命中
    assert pii_find(out) == {}


def test_pii_find_does_not_flag_digests_or_plain_numbers() -> None:
    """摘要/普通数字不能被当成 PII——否则日志里的 `sha256:` 会被误杀。"""
    assert pii_find("sha256:" + "0123456789abcdef" * 4) == {}
    assert pii_find("latency_ms=1234 revision=1 task-0001:2:final.md") == {}
    assert pii_find("") == {}
    # 真实踩坑：摘要里恰好出现「1[3-9] + 9 位数字」的连续片段（obs-dsh.db 的 args_digest），
    # 不加「摘要上下文」守卫会得到一个假阳性手机号，还会把摘要本身改坏。
    tricky = "sha256:" + "13912345678ab" + "0" * 50
    assert pii_find(tricky) == {}
    out, hits = scrub_text(tricky)
    assert out == tricky and hits == {}


# ---------------------------------------------------------------------------
# 2. 键层脱敏
# ---------------------------------------------------------------------------


def test_scrub_attrs_masks_personal_keys_and_keeps_technical_keys() -> None:
    payload = {
        "name": "张三",
        "tool_name": "biz.draft.write",  # 技术键：不能屏蔽
        "model_name": "moe-a3b",
        "nested": [
            {"联系人": "李四", "phone": MOBILE},
            {"artifact_path": "artifacts/task-0001/r0002/final.md"},
        ],
        "note": f"联系电话 {LANDLINE}",
    }
    out, hits = scrub_attrs(payload)

    assert out["name"] == MASK
    assert out["tool_name"] == "biz.draft.write"
    assert out["model_name"] == "moe-a3b"
    assert out["nested"][0]["联系人"] == MASK
    assert out["nested"][0]["phone"] == MASK
    assert out["nested"][1]["artifact_path"] == "artifacts/task-0001/r0002/final.md"
    assert LANDLINE not in out["note"]
    assert hits.get("key:name") == 1
    assert hits.get("key:phone") == 1
    assert hits.get("landline") == 1
    assert pii_key_is_sensitive("contact_name") is True
    assert pii_key_is_sensitive("tool_name") is False


# ---------------------------------------------------------------------------
# 3. 落盘链路：store 三入口 + ingest 的 tool_result
# ---------------------------------------------------------------------------


def test_store_masks_pii_in_span_attrs_link_evidence_and_event_payload(tmp_path: Path) -> None:
    store = ObsStore(tmp_path / "obs.db")
    try:
        store.upsert_span(
            span_id="s1",
            trace_id="tr-task-0001",
            kind="tool",
            name="biz.draft.write",
            start_ns=1,
            end_ns=2,
            attrs={"phone": MOBILE, "note": f"id {ID_CARD}", "tool": "biz.draft.write"},
        )
        store.upsert_link(
            trace_id="tr-task-0001",
            gateway_call_id="call-1",
            evidence={"email": MAIL, "join_method": "exact"},
        )
        store.add_event(
            id="e1",
            trace_id="tr-task-0001",
            ts=1,
            name="approval.requested",
            payload={"contact": "王五", "request_id": "req-1"},
        )

        blob = json.dumps(
            {"spans": store.spans(), "links": store.links(), "events": store.events()},
            ensure_ascii=False,
        )
        assert pii_find(blob) == {}
        for raw in (MOBILE, ID_CARD, MAIL):
            assert raw not in blob
        span_attrs = store.spans()[0]["attrs"]
        assert span_attrs["note"] == f"id {MASK}"
        assert span_attrs["tool"] == "biz.draft.write"
        assert store.links()[0]["evidence"]["join_method"] == "exact"
        assert store.events()[0]["payload"]["request_id"] == "req-1"
    finally:
        store.close()


def test_ingest_tool_result_stores_shape_not_content(tmp_path: Path) -> None:
    """工具返回的公文正文不得进 obs_spans（旧实现写 `result_preview` 前 200 字）。"""
    body = "××县发展改革局关于做好2026年度重点项目申报工作的通知\n\n一、根据《××县政府投资项目管理办法》第十二条……"
    run_root = tmp_path / "run"
    session_dir = run_root / "dsh" / "S1-initial-01"
    session_dir.mkdir(parents=True)
    (session_dir / "meta.json").write_text(
        json.dumps(
            {
                "task_id": "S1-initial-01",
                "business_task_id": "task-0001",
                "session_id": "session-1",
                "scenario": "S1",
                "stage": "initial",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    rows = [
        {"type": "session", "sessionId": "session-1"},
        {
            "type": "tool_call",
            "callId": "call-1",
            "tool": "mcp__business__biz_draft_write",
            "input": {"task_id": "task-0001", "content": body},
        },
        {
            "type": "tool_result",
            "callId": "call-1",
            "status": "completed",
            "result": json.dumps(
                {
                    "ok": True,
                    "detail": {"draft_md": body},
                    "contact": f"联系人：张三　联系电话：{LANDLINE}",
                },
                ensure_ascii=False,
            ),
        },
    ]
    (session_dir / "events.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )

    db = tmp_path / "obs.db"
    code = ingest_main(
        [
            "--run-dir",
            str(run_root),
            "--db",
            str(db),
            "--report",
            str(tmp_path / "report.json"),
            "--run-id",
            "run",
        ]
    )
    assert code == 0

    store = ObsStore(db)
    try:
        spans = store.spans()
        assert spans, "至少应有一个 tool span"
        blob = json.dumps(spans, ensure_ascii=False)
        # 正文与 PII 一律不得落盘
        assert "××县发展改革局" not in blob
        assert "第十二条" not in blob
        assert LANDLINE not in blob
        assert pii_find(blob) == {}
        tool_spans = [s for s in spans if s["kind"] == "tool"]
        shapes = [s["attrs"].get("result_shape") for s in tool_spans]
        assert any(shape and shape.startswith("<json keys=") for shape in shapes)
        assert all("result_preview" not in s["attrs"] for s in tool_spans)
    finally:
        store.close()


def test_describe_value_never_returns_content() -> None:
    long_text = "国务院办公厅关于进一步加强安全生产工作的通知\n\n一、……"
    assert "国务院" not in describe_value(long_text)
    assert describe_value(long_text).startswith("<text;chars=")

    described = describe_value({"detail": {"draft_md": long_text}, "ok": True})
    assert "draft_md" in described  # 键名可见：审计员能看出返回了什么形状
    assert "国务院" not in described
    assert describe_value(None) is None


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__]))
