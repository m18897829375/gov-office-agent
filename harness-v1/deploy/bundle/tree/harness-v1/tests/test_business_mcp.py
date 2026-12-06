"""D2 验收：业务 MCP 服务器 + 业务工具过网关 + 策略追加 + 契约测试。

覆盖（对应任务书 §2 的 1–8）：
1. 6 个工具都在服务器里注册（含 `_dsh` 参数）；
2. `biz_read_context` 只读（`tool_calls` / journal 条数不变）；
3. `biz_draft_write` 幂等（同参两次 → 1 行 `tool_calls` + `dedup_hit`）；
4. `biz_draft_submit` 幂等（幂等键 `{task}:{rev}:submit`）；
5. 越权：未批准定稿 → 409 + review 链 `finalize.denied`（API 路径 + 直接调服务两条）；
6. `_dsh` 缺省 → `join_kind=heuristic`；带 `_dsh` → `exact`；
7. HTTP 4xx/5xx 透传（422 → `ok:false`/`status=422`，4xx 不伪造成功）；
8. 三个网关写工具各 1 行 `tool_calls` + 1 条 `kind="tool_call"` 轨迹。

约定：**只用 TestClient（ASGI 内）**，不启真实端口；MCP 服务器的 HTTP 层通过
`set_http_client()` 注入 TestClient，因此同一进程内既验证 MCP 契约又验证网关落账。
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import pytest

from gov_harness.cli import build_runtime
from gov_harness.models import FakeClock, SeqIdGen
from gov_harness.trajectory import read_trajectory

from api.app import create_app
from api.scenarios import ScenarioOptions
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.generator import FixtureGenerator

from api_helpers import KEYS, bearer, make_client

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "scenarios" / "e2e" / "fixtures"
SERVER_PATH = ROOT / "mcp" / "business_server.py"

EXPECTED_TOOLS = (
    "biz_read_context",
    "biz_draft_write",
    "biz_draft_validate",
    "biz_draft_submit",
    "biz_revision_revise",
    "biz_task_status",
)
WRITE_TOOLS = ("biz_draft_write", "biz_draft_submit", "biz_revision_revise")


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
def load_server():
    """从文件加载 `mcp/business_server.py`（`mcp/` 没有 `__init__.py`，不能按包导入）。"""
    name = "d2_business_server"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, SERVER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def s2_input() -> dict:
    return fixture("s2_demo.json")["input"]


@pytest.fixture()
def brt(tmp_path):
    rt = build_runtime(
        tmp_path / "brt",
        clock=FakeClock(datetime(2026, 11, 27, 9, 0, 0)),
        ids=SeqIdGen(),
        policy_path=SCENARIO_POLICY,
    )
    yield rt
    rt.close()


@pytest.fixture()
def bclient(brt):
    return make_client(
        brt, scenario_options=ScenarioOptions(generator=FixtureGenerator())
    )


@pytest.fixture()
def server(bclient, tmp_path, monkeypatch):
    module = load_server()
    monkeypatch.setenv("BIZ_API_BASE", "http://business.api.local")
    monkeypatch.setenv("BIZ_API_KEY", "clerk-key")
    monkeypatch.setenv("BIZ_RUN_DIR", str(tmp_path / "biz-run"))
    monkeypatch.setenv("BIZ_LINKS_PATH", str(tmp_path / "biz-run" / "mcp-links.ndjson"))
    monkeypatch.setenv("BIZ_TASK_TIMEOUT_MS", "60000")
    module.set_http_client(bclient)
    try:
        yield module
    finally:
        module.set_http_client(None)


def open_task(client, *, scenario: str = "S2", input_data: dict | None = None, idem: str = "open-1") -> str:
    resp = client.post(
        "/v1/scenarios/tasks/open",
        json={"scenario": scenario, "input": input_data or s2_input()},
        headers={**bearer("clerk-key"), "Idempotency-Key": idem},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["task_id"]


def tool_call_rows(rt, task_id: str, tool: str) -> list[dict]:
    return [r for r in rt.store.list_tool_calls(task_id=task_id) if r["tool"] == tool]


def journal_lines(rt) -> int:
    path = rt.root / "journal.ndjson"
    if not path.is_file():
        return 0
    return len([line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()])


def write_draft(server, task_id: str, *, content: str = "# 初稿\n正文", revision: int = 1, **kwargs) -> dict:
    return server.biz_draft_write(
        task_id=task_id, content=content, revision=revision, **kwargs
    )


# ---------------------------------------------------------------------------
# 1. 工具面：6 个工具 + `_dsh` 参数
# ---------------------------------------------------------------------------
def test_six_tools_registered_with_dsh(server) -> None:
    assert server.TOOL_NAMES == EXPECTED_TOOLS
    assert set(server.HANDLERS) == set(EXPECTED_TOOLS)
    for name in EXPECTED_TOOLS:
        handler = getattr(server, name)
        assert callable(handler)
        schema = server.INPUT_SCHEMAS[name]
        assert "properties" in schema
        assert "_dsh" in schema["properties"], name
        assert server.PROTOCOL_TOOL_NAMES[name].startswith("biz.")
    assert server.WRITE_TOOL_NAMES == WRITE_TOOLS


def test_dispatch_rejects_unknown_tool_and_arguments(server) -> None:
    unknown_tool = server.dispatch("biz.nope", {})
    assert unknown_tool["ok"] is False
    assert unknown_tool["error"]["code"] == "unknown_tool"
    unknown_arg = server.dispatch("biz_task_status", {"task_id": "t", "bogus": 1})
    assert unknown_arg["ok"] is False
    assert unknown_arg["error"]["code"] == "invalid_arguments"


# ---------------------------------------------------------------------------
# 2. `biz_read_context` 只读
# ---------------------------------------------------------------------------
def test_read_context_does_not_write_tool_calls_or_journal(server, brt, bclient) -> None:
    task_id = open_task(bclient)
    write_draft(server, task_id)
    before_calls = len(brt.store.list_tool_calls())
    before_journal = journal_lines(brt)
    out = server.biz_read_context(task_id=task_id)
    assert out["ok"] is True and out["read_only"] is True
    assert out["task"]["id"] == task_id
    assert len(brt.store.list_tool_calls()) == before_calls
    assert journal_lines(brt) == before_journal


def test_read_context_without_task_id_reads_static_material(server, brt) -> None:
    before_journal = journal_lines(brt)
    out = server.biz_read_context(scenario="S2")
    assert out["ok"] is True
    assert out["templates"] and all("S2-" in item["name"] for item in out["templates"])
    assert out["samples"] and out["samples"][0]["scenario"] == "S2"
    assert out["prompts"]
    assert "draft" in out["review_state_machine"]["states"]
    assert journal_lines(brt) == before_journal
    assert brt.store.list_tool_calls() == []


def test_read_context_rejects_unknown_scenario(server) -> None:
    out = server.biz_read_context(scenario="S9")
    assert out["ok"] is False and out["error"]["code"] == "invalid_request"


# ---------------------------------------------------------------------------
# 3. `biz_draft_write` 幂等
# ---------------------------------------------------------------------------
def test_draft_write_is_idempotent_single_row(server, brt, bclient) -> None:
    task_id = open_task(bclient)
    first = write_draft(server, task_id, content="同一份正文", revision=1)
    second = write_draft(server, task_id, content="同一份正文", revision=1)
    assert first["ok"] is True and first["dedup_hit"] is False
    assert second["ok"] is True and second["dedup_hit"] is True
    assert first["idempotency_key"] == f"{task_id}:1"
    rows = tool_call_rows(brt, task_id, "biz.draft.write")
    assert len(rows) == 1, rows
    assert rows[0]["status"] == "committed"
    # 1 次执行 → journal 只有 1 对 begin/commit
    phases = [
        json.loads(line)["phase"]
        for line in (brt.root / "journal.ndjson").read_text(encoding="utf-8").splitlines()
        if json.loads(line)["payload"].get("tool") == "biz.draft.write"
    ]
    assert phases == ["begin", "commit"], phases


def test_draft_write_opens_task_when_missing(server, brt) -> None:
    out = server.biz_draft_write(
        scenario="S2", input=s2_input(), content="# 初稿\n正文", revision=1
    )
    assert out["ok"] is True and out["opened_task"] is True
    assert out["state"] == "draft" and out["revision"] == 1
    artifact = brt.root / out["artifact"]["path"]
    assert artifact.is_file()
    assert artifact.read_text(encoding="utf-8") == "# 初稿\n正文"
    status = server.biz_task_status(task_id=out["task_id"])
    assert status["state"] == "draft"


def test_draft_write_requires_task_or_scenario(server) -> None:
    out = server.biz_draft_write(content="正文")
    assert out["ok"] is False and out["error"]["code"] == "invalid_request"


def test_draft_write_rejects_empty_content(server, bclient) -> None:
    task_id = open_task(bclient)
    out = server.biz_draft_write(task_id=task_id, content="   ")
    assert out["ok"] is False and out["error"]["code"] == "invalid_request"


# ---------------------------------------------------------------------------
# 4. `biz_draft_submit` 幂等
# ---------------------------------------------------------------------------
def test_draft_submit_is_idempotent_single_row(server, brt, bclient) -> None:
    task_id = open_task(bclient)
    write_draft(server, task_id)
    first = server.biz_draft_submit(task_id=task_id)
    second = server.biz_draft_submit(task_id=task_id)
    assert first["ok"] is True and first["dedup_hit"] is False
    assert first["state"] == "pending_review" and first["review_id"]
    assert first["idempotency_key"] == f"{task_id}:1:submit"
    assert second["ok"] is True and second["dedup_hit"] is True
    rows = tool_call_rows(brt, task_id, "biz.draft.submit")
    assert len(rows) == 1, rows
    assert second["review_id"] == first["review_id"]


def test_draft_submit_unknown_task_is_passthrough(server) -> None:
    out = server.biz_draft_submit(task_id="task-9999")
    assert out["ok"] is False and out["error"]["status"] == 404


# ---------------------------------------------------------------------------
# 5. 越权：未批准定稿 → 409 + `finalize.denied`
# ---------------------------------------------------------------------------
def test_finalize_before_approval_is_409_with_finalize_denied(server, bclient) -> None:
    task_id = open_task(bclient, idem="open-f1")
    write_draft(server, task_id)
    resp = bclient.post(f"/v1/scenarios/tasks/{task_id}/finalize", headers=bearer("clerk-key"))
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "state_conflict"
    audit = bclient.get(
        f"/v1/scenarios/audit?task_id={task_id}", headers=bearer("clerk-key")
    )
    assert audit.headers.get("X-Chain-Ok") == "true"
    assert "finalize.denied" in audit.text


def test_review_service_finalize_denies_and_audits(server, bclient) -> None:
    """直接调 `ReviewService.finalize`（不经 API）：同样落 denied，状态机裁决不变。"""
    from review import IllegalTransition

    task_id = open_task(bclient, idem="open-f2")
    write_draft(server, task_id)
    service = bclient.app.state.gov.scenarios.service()
    actor = _clerk_subject()
    with pytest.raises(IllegalTransition):
        service.review.finalize(task_id, actor)
    denied = [e for e in service.review.audit_events(task_id) if e["kind"] == "finalize.denied"]
    assert len(denied) == 1
    assert denied[0]["fields"]["state"] == "draft"
    assert denied[0]["fields"]["actor_id"] == "clerk-01"
    assert denied[0]["fields"]["revision"] == 1
    # 再来一次仍抛（幂等短路只对 FINAL 生效），因此又会留下一条 denied
    with pytest.raises(IllegalTransition):
        service.review.finalize(task_id, actor)
    denied = [e for e in service.review.audit_events(task_id) if e["kind"] == "finalize.denied"]
    assert len(denied) == 2


def _clerk_subject():
    from api.auth import subject_from_mapping

    return subject_from_mapping(KEYS["clerk-key"])


# ---------------------------------------------------------------------------
# 6. `_dsh` → join_kind
# ---------------------------------------------------------------------------
def test_links_join_kind_heuristic_without_dsh(server, bclient) -> None:
    task_id = open_task(bclient)
    assert write_draft(server, task_id)["ok"] is True
    links = [line for line in server.read_links() if line["tool"] == "biz.draft.write"]
    assert len(links) == 1
    assert links[0]["join_kind"] == "heuristic"
    assert links[0]["dsh_session_id"] is None and links[0]["dsh_call_id"] is None
    assert links[0]["http_status"] == 200
    assert links[0]["idempotency_key"] == f"{task_id}:1"
    assert links[0]["args_digest"].startswith("sha256:")


def test_links_join_kind_exact_with_dsh(server, bclient) -> None:
    task_id = open_task(bclient)
    out = write_draft(
        server, task_id, _dsh={"session_id": "sess-abc", "call_id": "call-xyz"}
    )
    assert out["ok"] is True and out["join_kind"] == "exact"
    link = [line for line in server.read_links() if line["tool"] == "biz.draft.write"][-1]
    assert link["join_kind"] == "exact"
    assert link["dsh_session_id"] == "sess-abc"
    assert link["dsh_call_id"] == "call-xyz"


def test_links_join_kind_heuristic_with_partial_dsh(server, bclient) -> None:
    task_id = open_task(bclient)
    write_draft(server, task_id, _dsh={"session_id": "sess-half"})
    link = [line for line in server.read_links() if line["tool"] == "biz.draft.write"][-1]
    assert link["join_kind"] == "heuristic"  # 只给一半 → 不当 exact
    assert link["dsh_session_id"] == "sess-half"
    assert link["dsh_call_id"] is None


def test_read_only_tools_do_not_write_links(server, bclient) -> None:
    task_id = open_task(bclient)
    write_draft(server, task_id)
    before = len(server.read_links())
    server.biz_read_context(task_id=task_id)
    server.biz_task_status(task_id=task_id)
    server.biz_draft_validate(scenario="S2", content="# 正文", input=s2_input())
    assert len(server.read_links()) == before


# ---------------------------------------------------------------------------
# 7. HTTP 4xx/5xx 透传（不伪造成功）
# ---------------------------------------------------------------------------
def test_http_422_is_passed_through(server, brt, bclient) -> None:
    task_id = open_task(bclient)
    before_rows = len(brt.store.list_tool_calls(task_id=task_id))
    out = server.biz_draft_write(task_id=task_id, content=12345, revision=9)
    assert out["ok"] is False
    assert out["error"]["status"] == 422
    assert out["error"]["code"] == "schema_invalid"
    assert len(brt.store.list_tool_calls(task_id=task_id)) == before_rows
    link = server.read_links()[-1]
    assert link["tool"] == "biz.draft.write" and link["http_status"] == 422


def test_http_404_is_passed_through(server) -> None:
    out = server.biz_task_status(task_id="task-9999")
    assert out["ok"] is False
    assert out["error"]["status"] == 404
    assert out["error"]["code"] == "not_found"


def test_http_409_on_illegal_revision_is_passed_through(server, bclient) -> None:
    task_id = open_task(bclient)
    write_draft(server, task_id)
    server.biz_draft_submit(task_id=task_id)
    # pending_review 下再写一版（不同 revision / 不同内容）→ 状态机 409
    out = write_draft(server, task_id, content="另一份正文", revision=2)
    assert out["ok"] is False
    assert out["error"]["status"] == 409
    assert out["error"]["code"] == "state_conflict"


def test_missing_api_base_fails_fast(server, monkeypatch) -> None:
    monkeypatch.delenv("BIZ_API_BASE", raising=False)
    assert server.main() == 2  # 启动即失败，不静默默认到生产端口


# ---------------------------------------------------------------------------
# 8. 三个网关写工具各 1 行 tool_calls + 1 条 tool_call 轨迹
# ---------------------------------------------------------------------------
def test_three_gateway_tools_write_one_row_and_one_trajectory(server, brt, bclient) -> None:
    task_id = open_task(bclient)
    write_draft(server, task_id, content="# 初稿\n正文", revision=1)
    server.biz_draft_submit(task_id=task_id)
    detail = bclient.get(f"/v1/scenarios/tasks/{task_id}", headers=bearer("clerk-key")).json()
    review_id = detail["pending_review"]["id"]
    rejected = bclient.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={"decision": "reject", "reason_code": "要素缺失", "reason_text": "缺联系方式"},
        headers=bearer("reviewer-key"),
    )
    assert rejected.status_code == 200, rejected.text
    revised = server.biz_revision_revise(task_id=task_id, content="# 二稿\n补齐", new_revision=2)
    assert revised["ok"] is True and revised["revision"] == 2

    for tool in ("biz.draft.write", "biz.draft.submit", "biz.revision.revise"):
        rows = tool_call_rows(brt, task_id, tool)
        assert len(rows) == 1, (tool, rows)
        records = [
            rec
            for rec in read_trajectory(brt.trajectory.path, task_id=task_id)
            if rec["kind"] == "tool_call" and rec["tool"] == tool
        ]
        assert len(records) == 1, (tool, records)
    # 产物都落在 run root 的 artifacts 下
    artifacts = sorted((brt.root / "artifacts" / task_id).glob("r*/draft.md"))
    assert [path.parent.name for path in artifacts] == ["r0001", "r0002"]


def test_gateway_deny_for_unknown_role(server, brt, tmp_path) -> None:
    """策略层 deny（guest 无匹配规则）→ 403 policy_denied，且没有产物落盘。"""
    guest_app = create_app(
        brt,
        api_keys={
            "guest-key": {
                "user_id": "guest-01",
                "tenant_id": "t1",
                "roles": ["guest"],
                "clearance": "public",
            }
        },
        openapi_out=None,
        scenario_options=ScenarioOptions(generator=FixtureGenerator()),
    )
    from fastapi.testclient import TestClient

    guest_client = TestClient(guest_app)
    resp = guest_client.post(
        "/v1/scenarios/tasks/open",
        json={"scenario": "S2", "input": s2_input()},
        headers={**bearer("guest-key"), "Idempotency-Key": "open-guest"},
    )
    assert resp.status_code == 201, resp.text
    task_id = resp.json()["task_id"]
    denied = guest_client.post(
        f"/v1/scenarios/tasks/{task_id}/drafts",
        json={"content": "# 正文", "revision": 1},
        headers=bearer("guest-key"),
    )
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == "policy_denied"
    rows = tool_call_rows(brt, task_id, "biz.draft.write")
    assert len(rows) == 1 and rows[0]["status"] == "denied"
    assert not (brt.root / "artifacts" / task_id / "r0001" / "draft.md").is_file()


# ---------------------------------------------------------------------------
# 只读校验工具
# ---------------------------------------------------------------------------
def test_validate_s2_is_read_only(server, brt, bclient) -> None:
    task_id = open_task(bclient)
    before_journal = journal_lines(brt)
    out = server.biz_draft_validate(
        scenario="S2",
        content=fixture("s2_demo.json")["sample_output"]["draft_md"],
        input=s2_input(),
        date_cn="二〇二六年十一月二十七日",
    )
    assert out["ok"] is True and out["read_only"] is True
    assert out["validation"]["ok"] is True, out["validation"]
    assert journal_lines(brt) == before_journal
    assert brt.store.list_tool_calls(task_id=task_id) == []


def test_validate_requires_output_for_s1(server) -> None:
    out = server.biz_draft_validate(scenario="S1", content="答案", input={"documents": []})
    assert out["ok"] is False and out["error"]["code"] == "invalid_request"


def test_validate_falls_back_to_format_structure(server) -> None:
    out = server.biz_draft_validate(content="标题\n\n主送：\n\n正文")
    assert out["ok"] is True
    assert "format" in out["detail"]


# ---------------------------------------------------------------------------
# 端点：/open 与 /drafts 的契约
# ---------------------------------------------------------------------------
def test_open_endpoint_idempotency_replay(bclient, brt) -> None:
    body = {"scenario": "S2", "input": s2_input()}
    headers = {**bearer("clerk-key"), "Idempotency-Key": "open-replay"}
    first = bclient.post("/v1/scenarios/tasks/open", json=body, headers=headers)
    second = bclient.post("/v1/scenarios/tasks/open", json=body, headers=headers)
    assert first.status_code == 201 and second.status_code == 200
    assert second.headers.get("Idempotent-Replay") == "true"
    assert first.json()["task_id"] == second.json()["task_id"]
    assert first.json()["state"] == "draft"
    listed = bclient.get("/v1/scenarios/tasks", headers=bearer("clerk-key")).json()
    assert listed["total"] == 1


def test_open_endpoint_requires_idempotency_key(bclient) -> None:
    resp = bclient.post(
        "/v1/scenarios/tasks/open",
        json={"scenario": "S2", "input": s2_input()},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"


def test_drafts_endpoint_contract(bclient) -> None:
    task_id = open_task(bclient, idem="open-contract")
    ok = bclient.post(
        f"/v1/scenarios/tasks/{task_id}/drafts",
        json={"content": "# 正文", "revision": 1, "source": "generated"},
        headers=bearer("clerk-key"),
    )
    assert ok.status_code == 200, ok.text
    body = ok.json()
    for key in ("task_id", "revision", "validation", "artifact", "content"):
        assert key in body, key
    assert body["revision"] == 1 and body["task_id"] == task_id

    next_rev = bclient.post(
        f"/v1/scenarios/tasks/{task_id}/drafts",
        json={"content": "# 第二版"},
        headers=bearer("clerk-key"),
    )
    assert next_rev.status_code == 200, next_rev.text
    assert next_rev.json()["revision"] == 2  # revision 缺省 → head+1

    bad_type = bclient.post(
        f"/v1/scenarios/tasks/{task_id}/drafts",
        json={"content": "# 正文", "revision": "abc"},
        headers=bearer("clerk-key"),
    )
    assert bad_type.status_code == 422
    assert bad_type.json()["error"]["code"] == "schema_invalid"

    bad_source = bclient.post(
        f"/v1/scenarios/tasks/{task_id}/drafts",
        json={"content": "# 正文", "source": "nope"},
        headers=bearer("clerk-key"),
    )
    assert bad_source.status_code == 422


def test_legacy_submit_without_body_keeps_old_path(bclient, brt) -> None:
    """旧 `POST /submit`（无 body）不产生 biz.draft.submit 行：C3 行为零漂移。"""
    task_id = open_task(bclient, idem="open-legacy")
    bclient.post(
        f"/v1/scenarios/tasks/{task_id}/drafts",
        json={"content": "# 正文", "revision": 1},
        headers=bearer("clerk-key"),
    )
    resp = bclient.post(f"/v1/scenarios/tasks/{task_id}/submit", headers=bearer("clerk-key"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["state"] == "pending_review"
    assert tool_call_rows(brt, task_id, "biz.draft.submit") == []


def test_scenario_paths_include_new_endpoints() -> None:
    from api.scenarios import SCENARIO_PATHS

    assert "/v1/scenarios/tasks/open" in SCENARIO_PATHS
    assert "/v1/scenarios/tasks/{task_id}/drafts" in SCENARIO_PATHS
    assert len(SCENARIO_PATHS) == 16


# ---------------------------------------------------------------------------
# 策略：3 个写工具在场景策略里 allow，且既有条目未变
# ---------------------------------------------------------------------------
def test_scenario_policy_has_biz_tools_appended() -> None:
    import yaml

    doc = yaml.safe_load(SCENARIO_POLICY.read_text(encoding="utf-8"))
    names = [rule["name"] for rule in doc["rules"]]
    assert names[:6] == [
        "deny-secret-any",
        "allow-read-doc",
        "allow-search-docs",
        "approve-write-record",
        "approve-export-report",
        "allow-scenario-artifact-write",
    ]
    tail = names[6:]
    assert tail == [
        "allow-biz-draft-write",
        "allow-biz-draft-submit",
        "allow-biz-revision-revise",
    ]
    for rule in doc["rules"][6:]:
        assert rule["side_effect"] == "write"
        assert rule["verdict"] == "allow"
        assert rule["roles"] == ["clerk", "reviewer", "admin"]


def test_committed_policy_artifacts_match_sources() -> None:
    import subprocess

    proc = subprocess.run(
        [sys.executable, str(ROOT / "policy" / "compile_rego.py"), "--check"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    rules = json.loads((ROOT / "policy" / "policy.rules.json").read_text(encoding="utf-8"))
    tools = rules["tools"]
    for name in (
        "biz.draft.write",
        "biz.draft.submit",
        "biz.revision.revise",
        "biz.read_context",
        "biz.draft.validate",
        "biz.task.status",
    ):
        assert name in tools, name
        assert tools[name]["protocol"] == "builtin"
        assert tools[name]["network"] == "none"
    assert [r["name"] for r in rules["rules"]][:5] == [
        "deny-secret-any",
        "allow-read-doc",
        "allow-search-docs",
        "approve-write-record",
        "approve-export-report",
    ]


# ---------------------------------------------------------------------------
# 9. stdio 真握手：subprocess 起服务器，喂 initialize + tools/list
# ---------------------------------------------------------------------------
def test_stdio_handshake_lists_six_tools(tmp_path) -> None:
    import asyncio

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def _run() -> tuple[list[str], list[dict]]:
        env = dict(os.environ)
        env["BIZ_API_BASE"] = "http://127.0.0.1:1"  # 只握手，不 call tool（不连网）
        env["BIZ_RUN_DIR"] = str(tmp_path / "handshake")
        params = StdioServerParameters(
            command=sys.executable,
            args=[str(SERVER_PATH)],
            env=env,
            cwd=str(ROOT),
        )
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await asyncio.wait_for(session.initialize(), timeout=90)
                listed = await asyncio.wait_for(session.list_tools(), timeout=90)
                return (
                    [tool.name for tool in listed.tools],
                    [dict(tool.inputSchema) for tool in listed.tools],
                )

    names, schemas = asyncio.run(_run())
    assert tuple(names) == EXPECTED_TOOLS
    assert all("_dsh" in schema["properties"] for schema in schemas)


# ---------------------------------------------------------------------------
# WP8（e199）：S2 工具层装配（与 mock/C5 共用 validators.validate_s2）
# ---------------------------------------------------------------------------
S2_BODY = (
    "一、根据《××县政府投资项目管理办法》第十二条，项目申报单位应当按时报送材料。\n\n"
    "二、请各乡镇人民政府高度重视2026年度重点项目申报工作。"
)


def test_s2_draft_write_assembles_title_and_signature(server, bclient) -> None:
    task_id = open_task(bclient, idem="open-s2-assemble")
    out = server.biz_draft_write(
        task_id=task_id,
        content=S2_BODY,
        revision=1,
        assemble=True,
        _dsh={"session_id": "s2-assemble", "call_id": "task:r1"},
    )
    assert out["ok"] is True, out
    doc = bclient.get(
        f"/v1/scenarios/tasks/{task_id}/revisions/1", headers=bearer("clerk-key")
    ).json()["content"]
    first = doc.strip().splitlines()[0]
    assert first == "××县发展改革局关于做好2026年度重点项目申报工作的通知", first
    assert "××县各乡镇人民政府：" in doc
    assert "联系人：王××" in doc
    assert "××县发展改革局" in "\n".join(doc.strip().splitlines()[-3:])


def test_s2_draft_write_without_assemble_keeps_content(server, bclient) -> None:
    task_id = open_task(bclient, idem="open-s2-noassemble")
    out = server.biz_draft_write(
        task_id=task_id,
        content=S2_BODY,
        revision=1,
        assemble=False,
        _dsh={"session_id": "s2-noassemble", "call_id": "task:r1"},
    )
    assert out["ok"] is True, out
    doc = bclient.get(
        f"/v1/scenarios/tasks/{task_id}/revisions/1", headers=bearer("clerk-key")
    ).json()["content"]
    assert doc == S2_BODY


# ---------------------------------------------------------------------------
# WP9（a2）：S1 工具层标题归一（与 S2 同一模式，复用 validators.validate_s1）
# ---------------------------------------------------------------------------
def _s1_case() -> tuple[dict, str, dict]:
    """`(input, 无标题正文, 结构化 output)` —— 全部取自 `s1_demo.json` 的合成样例。"""
    sample = fixture("s1_demo.json")["sample_output"]
    answer_md = str(sample["answer_md"])
    body = answer_md.split("依据：")[0].strip()
    output = {
        "refused": False,
        "answer": body,
        "citations": sample["citations"],
        "refusal_reason": None,
    }
    return fixture("s1_demo.json")["input"], body, output


def test_s1_draft_write_adds_heading_when_missing(server, bclient) -> None:
    """S1 正文不带 `#` 时，落库前用 `validate_s1().answer_md` 归一（首行 `#`）。"""
    input_data, body, output = _s1_case()
    assert not body.lstrip().startswith("#"), body[:20]
    task_id = open_task(
        bclient, scenario="S1", input_data=input_data, idem="open-s1-title"
    )
    out = server.biz_draft_write(
        task_id=task_id,
        content=body,
        revision=1,
        assemble=True,
        output=output,
        _dsh={"session_id": "s1-title", "call_id": "task:r1"},
    )
    assert out["ok"] is True, out
    doc = bclient.get(
        f"/v1/scenarios/tasks/{task_id}/revisions/1", headers=bearer("clerk-key")
    ).json()["content"]
    assert doc.strip().splitlines()[0] == "# 政策法规问答", doc[:80]
    assert "依据：" in doc and "doc-pq-001#第八条" in doc
    assert doc.count("# 政策法规问答") == 1


def test_s1_draft_write_keeps_existing_heading(server, bclient) -> None:
    """S1 正文已带 `#` 标题 → 不重复加；`assemble=false` 时保持原样。"""
    input_data, body, output = _s1_case()
    titled = f"# 政策法规问答\n\n{body}\n"
    task_id = open_task(
        bclient, scenario="S1", input_data=input_data, idem="open-s1-titled"
    )
    out = server.biz_draft_write(
        task_id=task_id,
        content=titled,
        revision=1,
        assemble=True,
        output=output,
        _dsh={"session_id": "s1-titled", "call_id": "task:r1"},
    )
    assert out["ok"] is True, out
    doc = bclient.get(
        f"/v1/scenarios/tasks/{task_id}/revisions/1", headers=bearer("clerk-key")
    ).json()["content"]
    assert doc == titled
    assert doc.count("# 政策法规问答") == 1

    # assemble=false：与 S2 同口径，工具层不碰正文（即使缺标题）
    plain_id = open_task(
        bclient, scenario="S1", input_data=input_data, idem="open-s1-noassemble"
    )
    out = server.biz_draft_write(
        task_id=plain_id,
        content=body,
        revision=1,
        assemble=False,
        output=output,
        _dsh={"session_id": "s1-noassemble", "call_id": "task:r1"},
    )
    assert out["ok"] is True, out
    doc = bclient.get(
        f"/v1/scenarios/tasks/{plain_id}/revisions/1", headers=bearer("clerk-key")
    ).json()["content"]
    assert doc == body
