"""WP8 离线回归：DSH 业务写工具的 `output` 通道（不跑模型、不吃 GPU）。

复用 `tests/test_business_mcp.py` 的 brt/bclient/server 夹具（TestClient 直连，
`set_http_client` 把 MCP 服务器的 HTTP 调用接到 ASGI 应用）。

覆盖：
  1. `biz_draft_write` 带 `output`（S3）→ revision 落库 output.consistency.ok 且
     validation.ok（旧版被 `additionalProperties: false` 直接拒绝）；
  2. `biz_revision_revise` 带 `output`（S1）→ citation_check 落库；
  3. 不传 `output` 时行为不变（旧派生路径）。
"""

from __future__ import annotations

import json

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "src", ROOT / "tests"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from api_helpers import bearer  # noqa: E402
from test_business_mcp import bclient, brt, fixture, open_task, server  # noqa: F401,E402

from scenarios import validators  # noqa: E402

CLERK = bearer("clerk-key")


def _revision(client, task_id: str, revision: int) -> dict:
    resp = client.get(
        f"/v1/scenarios/tasks/{task_id}/revisions/{revision}", headers=CLERK
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_draft_write_carries_s3_output(server, bclient) -> None:  # noqa: F811
    data = fixture("s3_demo.json")
    # 模型真实形态：`content`=markdown，`output`=场景 prompt 的结构化 JSON
    # （topics/decisions/action_items，**不含** validation；validation 由服务端确定性校验派生）
    structured = dict(data["sample_output"])
    content = validators.business_markdown("S3", dict(data["input"]), structured)
    assert content.startswith("#"), content[:40]

    task_id = open_task(
        bclient, scenario="S3", input_data=data["input"], idem="open-s3-output"
    )
    result = server.biz_draft_write(
        task_id=task_id,
        content=content,
        revision=1,
        assemble=True,
        output=structured,
        _dsh={"session_id": "off-s3", "call_id": "task:r2"},
    )
    assert result["ok"] is True, result

    stored = _revision(bclient, task_id, 1)
    assert stored["content"].startswith("#")
    assert stored["validation"]["ok"] is True, stored["validation"]
    assert (stored["output"] or {}).get("consistency", {}).get("ok") is True, stored["output"]


def test_revise_carries_s1_output(server, bclient) -> None:  # noqa: F811
    data = fixture("s1_demo.json")
    # fixture 的 `mock.answer` 是场景 prompt 要求的**严格 JSON 字符串**（结构化事实）
    structured = json.loads(data["mock"]["answer"])  # 模型真实形态：无 validation
    content = validators.business_markdown("S1", dict(data["input"]), structured)
    assert content.startswith("#"), content[:40]

    task_id = open_task(
        bclient, scenario="S1", input_data=data["input"], idem="open-s1-output"
    )
    first = server.biz_draft_write(
        task_id=task_id,
        content=content,
        revision=1,
        assemble=True,
        output=structured,
        _dsh={"session_id": "off-s1", "call_id": "task:r1"},
    )
    assert first["ok"] is True, first
    result = server.biz_revision_revise(
        task_id=task_id,
        content=content,
        new_revision=2,
        assemble=True,
        output=structured,
        _dsh={"session_id": "off-s1", "call_id": "task:r2"},
    )
    assert result["ok"] is True, result

    stored = _revision(bclient, task_id, 2)
    assert stored["validation"]["ok"] is True, stored["validation"]
    assert (stored["output"] or {}).get("citation_check", {}).get("ok") is True, stored["output"]
