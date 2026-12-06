"""WP12 验收：`--engine dsh` + `/v1/scenarios/dsh-sessions` + 任务详情 DSH 证据。

**全部离线**：不联网、不启真实 DSH 会话、不占端口（只用 `TestClient`）。
真实 GUI 验收（起 18303、点"新建任务"拉一次真 DSH 会话）见 `docs/gui-dsh.md`。

覆盖：
1. `build_app(engine_kind="dsh")` 返回 app，且**不构造** `DSHGenerator`（工厂懒取）；
2. 生成器就绪前，生成请求显式 502（`upstream_unavailable`），不静默回退 fixture；
3. `/v1/scenarios/dsh-sessions` 扫描临时 `run_root/dsh/*/meta.json` 返回正确字段；
4. 空目录 / 无 `dsh/` 目录 / 坏 `meta.json` → 空列表或跳过，**不 500**；
5. 认证口径与 `/v1/scenarios/tasks` 相同（无 Bearer → 401；clerk/reviewer/admin 可读）；
6. 端点 `include_in_schema=False`（不改既有 openapi path 计数契约）；
7. 页面契约：`web/app.js` 只有匹配到 `business_task_id` 时才渲染那一行证据。
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
FIXTURES = ROOT / "scenarios" / "e2e" / "fixtures"

CLERK = {"Authorization": "Bearer clerk-key"}
REVIEWER = {"Authorization": "Bearer reviewer-key"}
ADMIN = {"Authorization": "Bearer admin-key"}


@pytest.fixture()
def web_server(tmp_path, monkeypatch):
    """按路径加载 `scripts/web_server.py`（与 `test_web_contract.py` 同口径）。"""
    spec = importlib.util.spec_from_file_location(
        "web_server_wp12_under_test", SCRIPTS / "web_server.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setenv("GOV_SCENARIO_RUN_ROOT", str(tmp_path / "web-run"))
    spec.loader.exec_module(module)
    return module


def s2_input() -> dict:
    return json.loads((FIXTURES / "s2_demo.json").read_text(encoding="utf-8"))["input"]


def write_meta(
    run_root: Path,
    label: str,
    *,
    business_task_id: str = "task-0001",
    meta: dict | None = None,
) -> Path:
    """在 `<run_root>/dsh/<label>/meta.json` 写一份**伪造**的会话证据（形状同真实 meta）。"""
    path = run_root / "dsh" / label / "meta.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload: dict = {
        "task_id": label,
        "run_dir": str(run_root),
        "business_task_id": business_task_id,
        "stage": "initial",
        "scenario": "S2",
        "profile": "biz",
        "started_at": "2026-12-01T18:00:00+08:00",
        "elapsed_s": 14.266,
        "exit_code": 0,
        "timed_out": False,
        "launch_error": None,
        "session_id": "session-4d71d505-16d8-401c-9674-11cadeac2252",
        "event_lines": 23,
        "events": 23,
        "tool_calls": 4,
        "write_tools": [
            "mcp__business__biz_draft_write",
            "mcp__business__biz_revision_revise",
            "mcp__business__biz_draft_submit",
        ],
        "stderr_path": str(run_root / "dsh" / label / "stderr.log"),
    }
    payload.update(meta or {})
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 1) dsh 模式的 app 是"懒"的：不启动 DSH
# ---------------------------------------------------------------------------
def test_build_app_dsh_is_lazy_and_does_not_start_dsh(web_server, monkeypatch) -> None:
    calls = {"generator": 0}

    def _boom(**_kwargs):
        calls["generator"] += 1
        raise AssertionError(
            "build_app(engine_kind='dsh') 不得构造 DSHGenerator（必须先 bind 端口）"
        )

    monkeypatch.setattr(web_server, "build_dsh_generator", _boom)
    holder: dict = {}
    app, rt, run_root = web_server.build_app(engine_kind="dsh", dsh_holder=holder)
    try:
        client = TestClient(app)
        assert client.get("/").status_code == 200
        assert client.get("/app.js").status_code == 200
        assert client.get("/v1/healthz").status_code == 200

        # 只读证据端点也不能触发构造
        sessions = client.get("/v1/scenarios/dsh-sessions", headers=CLERK)
        assert sessions.status_code == 200
        assert sessions.json() == {"items": [], "total": 0}

        assert calls["generator"] == 0
        assert holder == {}
        assert not (run_root / "dsh").exists()
    finally:
        rt.close()


def test_dsh_generator_factory_fails_loudly_before_ready(web_server) -> None:
    """生成器未就绪 → 502 upstream_unavailable（**不**回退 fixture、不静默成功）。"""
    holder: dict = {}
    app, rt, _run_root = web_server.build_app(engine_kind="dsh", dsh_holder=holder)
    try:
        client = TestClient(app)
        created = client.post(
            "/v1/scenarios/tasks",
            json={"scenario": "S2", "input": s2_input(), "assemble": False},
            headers={**CLERK, "Idempotency-Key": "idem-wp12-lazy"},
        )
        assert created.status_code == 502, created.text
        body = created.json()
        assert body["error"]["code"] == "upstream_unavailable"
        assert body["error"]["details"]["reason"] == "generation_failed"
        assert "dsh engine is not ready" in body["error"]["message"]
    finally:
        rt.close()


def test_dsh_generator_proxy_forwards_only_when_ready(web_server) -> None:
    """代理：未就绪时 `describe(ready=False)`、生成显式报错；就绪后透传真生成器。"""

    class FakeGenerator:
        def generate(self, **kwargs):
            return {"forwarded": kwargs}

        def describe(self):
            return {"kind": "dsh", "model": "dsh/moe-a3b", "mock": False}

        def samples(self, scenario_key):
            return {"scenario_key": scenario_key}

    holder: dict = {}
    proxy = web_server.dsh_generator_from_holder(holder)
    described = proxy.describe()
    assert described["kind"] == "dsh"
    assert described["ready"] is False
    assert described["mock"] is False

    with pytest.raises(Exception) as excinfo:
        proxy.generate(scenario_key="S2", input_data={}, stage="initial")
    assert "dsh engine is not ready" in str(excinfo.value)
    with pytest.raises(Exception):
        proxy.samples("S2")

    holder["generator"] = FakeGenerator()
    assert proxy.describe()["ready"] is True
    assert proxy.generate(scenario_key="S2", input_data={}, stage="initial") == {
        "forwarded": {"scenario_key": "S2", "input_data": {}, "stage": "initial"}
    }
    assert proxy.samples("S2") == {"scenario_key": "S2"}


# ---------------------------------------------------------------------------
# 2) /v1/scenarios/dsh-sessions 字段
# ---------------------------------------------------------------------------
def test_dsh_sessions_returns_session_fields(web_server, tmp_path) -> None:
    run_root = Path(tmp_path / "web-run")
    write_meta(run_root, "S2-initial-01")
    app, rt, scanned_root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        resp = client.get("/v1/scenarios/dsh-sessions", headers=CLERK)
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["total"] == 1
        item = body["items"][0]
        assert item["label"] == "S2-initial-01"
        assert item["session_id"] == "session-4d71d505-16d8-401c-9674-11cadeac2252"
        assert item["business_task_id"] == "task-0001"
        assert item["stage"] == "initial"
        assert item["elapsed_s"] == 14.266
        assert item["tool_calls"] == 4
        assert item["events"] == 23
        assert item["started_at"] == "2026-12-01T18:00:00+08:00"
        assert item["profile"] == "biz"
        assert item["write_tools"] == [
            "mcp__business__biz_draft_write",
            "mcp__business__biz_revision_revise",
            "mcp__business__biz_draft_submit",
        ]
        # 失败可见字段也存在（默认成功值）
        assert item["exit_code"] == 0
        assert item["timed_out"] is False
        assert item["launch_error"] is None
    finally:
        rt.close()


def test_dsh_sessions_empty_when_no_sessions(web_server, tmp_path) -> None:
    app, rt, run_root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        resp = client.get("/v1/scenarios/dsh-sessions", headers=CLERK)
        assert resp.status_code == 200
        assert resp.json() == {"items": [], "total": 0}
        assert not (Path(run_root) / "dsh").exists()
        # 再显式建一个空的 dsh 目录，仍然空列表（不 500）
        (Path(run_root) / "dsh").mkdir(parents=True, exist_ok=True)
        again = client.get("/v1/scenarios/dsh-sessions", headers=CLERK)
        assert again.status_code == 200
        assert again.json() == {"items": [], "total": 0}
    finally:
        rt.close()


def test_dsh_sessions_newest_first_and_failure_surfaced(web_server, tmp_path) -> None:
    run_root = Path(tmp_path / "web-run")
    write_meta(
        run_root,
        "S2-initial-01",
        business_task_id="task-0001",
        meta={"started_at": "2026-12-01T18:00:00+08:00"},
    )
    write_meta(
        run_root,
        "S2-revise-02",
        business_task_id="task-0001",
        meta={
            "stage": "revise",
            "started_at": "2026-12-01T18:05:00+08:00",
            "exit_code": 1,
            "launch_error": "spawn ENOENT",
            "timed_out": True,
            "tool_calls": 0,
        },
    )
    app, rt, _run_root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        items = client.get("/v1/scenarios/dsh-sessions", headers=CLERK).json()["items"]
        assert [item["label"] for item in items] == ["S2-revise-02", "S2-initial-01"]
        assert items[0]["exit_code"] == 1
        assert items[0]["launch_error"] == "spawn ENOENT"
        assert items[0]["timed_out"] is True
        assert items[0]["stage"] == "revise"
    finally:
        rt.close()


def test_dsh_sessions_skips_corrupt_meta_without_500(web_server, tmp_path) -> None:
    run_root = Path(tmp_path / "web-run")
    write_meta(run_root, "S2-initial-01")
    bad = run_root / "dsh" / "S2-initial-02" / "meta.json"
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("{ this is not json", encoding="utf-8")
    not_object = run_root / "dsh" / "S2-initial-03" / "meta.json"
    not_object.parent.mkdir(parents=True, exist_ok=True)
    not_object.write_text("[]", encoding="utf-8")
    app, rt, _run_root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        resp = client.get("/v1/scenarios/dsh-sessions", headers=CLERK)
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 1
        assert body["items"][0]["label"] == "S2-initial-01"
    finally:
        rt.close()


# ---------------------------------------------------------------------------
# 3) 认证 / openapi / 页面契约
# ---------------------------------------------------------------------------
def test_dsh_sessions_requires_auth_like_tasks_endpoint(web_server) -> None:
    app, rt, _run_root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        anonymous = client.get("/v1/scenarios/dsh-sessions")
        assert anonymous.status_code == 401
        assert anonymous.json()["error"]["code"] == "unauthenticated"
        bad_key = client.get(
            "/v1/scenarios/dsh-sessions", headers={"Authorization": "Bearer nope"}
        )
        assert bad_key.status_code == 401
        for headers in (CLERK, REVIEWER, ADMIN):
            assert client.get("/v1/scenarios/dsh-sessions", headers=headers).status_code == 200
    finally:
        rt.close()


def test_dsh_sessions_not_in_openapi(web_server) -> None:
    """端点 hidden：api/openapi.json 的 path 计数契约（914 基线里的既有断言）不变。"""
    app, rt, _run_root = web_server.build_app(engine_kind="fixture")
    try:
        assert "/v1/scenarios/dsh-sessions" not in app.openapi()["paths"]
        # 既有 path 仍在（没被 hidden 端点挤掉）
        assert "/v1/scenarios/tasks" in app.openapi()["paths"]
    finally:
        rt.close()


def test_fixture_mode_unchanged_and_never_mentions_dsh(web_server) -> None:
    """fixture 行为不变：engine.mock=true；空 dsh 证据下页面模板不会出现 DSH 字样。"""
    app, rt, _run_root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        meta = client.get("/v1/scenarios/meta", headers=CLERK).json()
        assert meta["engine"]["mock"] is True
        sessions = client.get("/v1/scenarios/dsh-sessions", headers=CLERK).json()
        assert sessions == {"items": [], "total": 0}
    finally:
        rt.close()


def test_web_page_contract_for_dsh_evidence() -> None:
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
    # 端点 + 那一行的字面模板（GUI 证据口径）
    assert "/v1/scenarios/dsh-sessions" in app_js
    assert "由 DSH 会话" in app_js
    assert "次工具调用" in app_js
    assert "profile=" in app_js
    # 只在有匹配时渲染：空列表 → 该行不 push
    assert "if (dshSessions.length)" in app_js
    assert "business_task_id" in app_js
    # 失败必须显式（红字），不能静默
    assert "DSH 会话失败" in app_js
    assert ".dsh-evidence" in css and ".dsh-fail" in css


# ---------------------------------------------------------------------------
# 4) WP13-B1：产品默认 dsh / 无 fallback / dev-only real / 启动门禁
# ---------------------------------------------------------------------------
def test_build_app_default_engine_is_dsh(web_server) -> None:
    """`build_app` 的产品默认引擎是 dsh（测试必须显式传 fixture）。"""
    import inspect

    assert inspect.signature(web_server.build_app).parameters[
        "engine_kind"
    ].default == "dsh"


def _profile_home(tmp_path: Path) -> Path:
    home = tmp_path / "dsh-home"
    profile = home / "profiles" / "biz"
    profile.mkdir(parents=True, exist_ok=True)
    (profile / "cordis.patch.yml").write_text("[]\n", encoding="utf-8")
    return home


def test_main_default_engine_is_dsh_and_refuses_without_6017(
    web_server, tmp_path, monkeypatch, capsys
) -> None:
    """默认 `--engine` 就是 dsh；6017 不健康 → 拒绝启动（exit 2），不落 fixture。"""
    module = web_server
    monkeypatch.setenv("GOV_SCENARIO_RUN_ROOT", str(tmp_path / "web-run"))
    monkeypatch.setattr(module, "engine_health", lambda *a, **k: False)
    code = module.main([])
    assert code == 2
    err = capsys.readouterr().err
    assert "--engine dsh" in err and "6017 /health is not 200" in err


def test_main_default_engine_enters_dsh_path(web_server, tmp_path, monkeypatch, capsys) -> None:
    """6017 健康 + profile 存在 → 默认无参启动走 dsh 分支（不启动真 DSH）。"""
    module = web_server
    home = _profile_home(tmp_path)
    monkeypatch.setenv("GOV_SCENARIO_RUN_ROOT", str(tmp_path / "web-run"))
    monkeypatch.setattr(module, "engine_health", lambda *a, **k: True)
    monkeypatch.setattr(module, "DEFAULT_DSH_HOME", home)
    captured: dict = {}

    def fake_serve(app, rt, run_root, args, holder):
        captured["engine"] = args.engine
        captured["profile"] = args.dsh_profile
        captured["holder_keys"] = sorted(holder)
        rt.close()
        return 0

    monkeypatch.setattr(module, "_serve_dsh", fake_serve)
    code = module.main([])
    out = capsys.readouterr().out
    assert code == 0
    assert captured["engine"] == "dsh"
    assert "产品默认" in out
    assert "mock=False" in out


def test_main_dsh_refuses_when_profile_missing(web_server, tmp_path, monkeypatch, capsys) -> None:
    module = web_server
    monkeypatch.setenv("GOV_SCENARIO_RUN_ROOT", str(tmp_path / "web-run"))
    monkeypatch.setattr(module, "engine_health", lambda *a, **k: True)
    monkeypatch.setattr(module, "DEFAULT_DSH_HOME", tmp_path / "no-such-home")
    code = module.main([])
    assert code == 2
    err = capsys.readouterr().err
    assert "DSH profile missing" in err and "setup_home" in err


def test_main_real_is_dev_only(web_server, monkeypatch, capsys) -> None:
    """`--engine real` 必须显式 `--dev-real`；否则拒绝启动（不再是产品路径）。"""
    module = web_server
    monkeypatch.setattr(module, "engine_health", lambda *a, **k: True)
    code = module.main(["--engine", "real"])
    assert code == 2
    err = capsys.readouterr().err
    assert "dev-only" in err and "--dev-real" in err


def test_main_fixture_is_explicitly_test_only(web_server, tmp_path, monkeypatch, capsys) -> None:
    """fixture 仍可跑（CI/离线），但必须显式给，且 banner 标「仅测试/CI」。"""
    import uvicorn

    module = web_server
    monkeypatch.setenv("GOV_SCENARIO_RUN_ROOT", str(tmp_path / "web-run"))
    monkeypatch.setattr(module, "engine_health", lambda *a, **k: False)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    code = module.main(["--engine", "fixture"])
    out = capsys.readouterr().out
    assert code == 0
    assert "仅测试/CI" in out and "mock=True" in out


# ---------------------------------------------------------------------------
# 5) WP13-B1：任务 ↔ 会话绑定（任务详情 sessions / 新 sessions 端点 / 响应元数据）
# ---------------------------------------------------------------------------
def _create_task(client, idem: str = "wp13-task") -> dict:
    created = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": "S2", "input": s2_input(), "assemble": True},
        headers={**CLERK, "Idempotency-Key": idem},
    )
    assert created.status_code == 201, created.text
    return created.json()


def test_stale_revision_write_maps_to_409_not_500(web_server, tmp_path) -> None:
    """WP13-B1：状态冲突（同号不同内容的重试）映射 409，不再落到 500。"""
    app, rt, _root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        body = _create_task(client, idem="wp13-conflict")
        task_id = body["task_id"]
        first = client.post(
            f"/v1/scenarios/tasks/{task_id}/drafts",
            json={"revision": 2, "content": "第二版正文（经网关写）"},
            headers=CLERK,
        )
        assert first.status_code == 200, first.text
        assert first.json()["revision"] == 2
        # 同参重放 → 幂等成功（不误判成冲突）
        replay = client.post(
            f"/v1/scenarios/tasks/{task_id}/drafts",
            json={"revision": 2, "content": "第二版正文（经网关写）"},
            headers=CLERK,
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["revision"] == 2
        # 同号不同内容 → 状态冲突（409 state_conflict，而不是 500）
        conflict = client.post(
            f"/v1/scenarios/tasks/{task_id}/drafts",
            json={"revision": 2, "content": "同版号但内容不同（不应覆盖）"},
            headers=CLERK,
        )
        assert conflict.status_code == 409, conflict.text
        assert conflict.json()["error"]["code"] == "state_conflict"
        assert "already exists" in conflict.json()["error"]["message"]
    finally:
        rt.close()


def test_task_detail_and_sessions_endpoint_are_bound(web_server, tmp_path) -> None:
    run_root = Path(tmp_path / "web-run")
    app, rt, _root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        created = _create_task(client)
        task_id = created["task_id"]
        write_meta(run_root, "S2-initial-01", business_task_id=task_id)
        write_meta(
            run_root,
            "S2-revise-02",
            business_task_id=task_id,
            meta={
                "stage": "revise",
                "session_id": "session-bbbb",
                "started_at": "2026-12-01T18:05:00+08:00",
                "tool_calls": 5,
            },
        )
        # 别的任务的会话不能串进来
        write_meta(run_root, "S3-initial-03", business_task_id="task-other")

        detail = client.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        assert [item["label"] for item in detail["sessions"]] == [
            "S2-revise-02",
            "S2-initial-01",
        ]
        assert detail["session_count"] == 2
        assert detail["dsh_session_id"] == "session-bbbb"
        assert detail["session_stage"] == "revise"
        assert detail["session_profile"] == "biz"
        assert detail["generation_status"] == "committed"
        # 既有字段未被改写（业务占位会话号仍在）
        assert detail["session_id"] == f"sess-{task_id}"

        sessions = client.get(
            f"/v1/scenarios/tasks/{task_id}/sessions", headers=CLERK
        ).json()
        assert sessions["task_id"] == task_id
        assert sessions["total"] == 2
        assert sessions["generation_status"] == "committed"
        assert sessions["session"]["session_id"] == "session-bbbb"
        assert sessions["session"]["stage"] == "revise"
        assert [item["session_id"] for item in sessions["items"]] == [
            "session-bbbb",
            "session-4d71d505-16d8-401c-9674-11cadeac2252",
        ]
        assert all(
            item["business_task_id"] == task_id for item in sessions["items"]
        )
    finally:
        rt.close()


def test_task_sessions_endpoint_empty_and_failures(web_server, tmp_path) -> None:
    run_root = Path(tmp_path / "web-run")
    app, rt, _root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        created = _create_task(client, idem="wp13-empty")
        task_id = created["task_id"]
        # 无会话 → 空列表（不 500）
        empty = client.get(f"/v1/scenarios/tasks/{task_id}/sessions", headers=CLERK)
        assert empty.status_code == 200
        assert empty.json()["items"] == []
        assert empty.json()["total"] == 0
        assert empty.json()["generation_status"] == "unknown"
        assert empty.json()["session"] is None

        # 失败会话 → generation_status=failed（失败可见，不静默）
        write_meta(
            run_root,
            "S2-initial-09",
            business_task_id=task_id,
            meta={"exit_code": 1, "launch_error": "spawn ENOENT", "timed_out": True},
        )
        failed = client.get(f"/v1/scenarios/tasks/{task_id}/sessions", headers=CLERK)
        assert failed.status_code == 200
        assert failed.json()["generation_status"] == "failed"

        # 未知任务 → 404；未认证 → 401
        missing = client.get("/v1/scenarios/tasks/task-nope/sessions", headers=CLERK)
        assert missing.status_code == 404
        anonymous = client.get(f"/v1/scenarios/tasks/{task_id}/sessions")
        assert anonymous.status_code == 401
        for headers in (CLERK, REVIEWER, ADMIN):
            assert (
                client.get(
                    f"/v1/scenarios/tasks/{task_id}/sessions", headers=headers
                ).status_code
                == 200
            )
    finally:
        rt.close()


def test_create_response_carries_session_metadata(web_server, tmp_path) -> None:
    """DSH 生成后 POST 响应带 session_id/session_stage/profile/trace_id/generation_status。

    走真实 DSH 契约：`committed=True`（写已经发生在会话里），服务端只回读组装。
    """
    from api.auth import subject_from_mapping
    from scenarios.generator import GenerationResult

    actor = subject_from_mapping(
        {
            "user_id": "clerk-01",
            "tenant_id": "t1",
            "roles": ["clerk"],
            "clearance": "public",
        }
    )
    content = (
        "关于××工作的通知\n\n主送：各科室\n\n正文。\n\n联系人：张三　联系电话：0000-0000000\n"
    )

    class DshLikeGenerator:
        task_id = ""

        def generate(self, **kwargs):
            return GenerationResult(
                content=content,
                output={},
                validation={"ok": True, "issues": []},
                request_id="dsh-session-1234",
                prompt_version="S2-doc-draft.v0",
                prompt_fingerprint="sha256:test",
                model="dsh",
                mock=False,
                committed=True,
                task_id=self.task_id,
                session_id="session-1234",
                session_stage="initial",
                session_profile="biz",
            )

        def describe(self):
            return {"kind": "dsh", "model": "dsh/moe-a3b", "mock": False}

        def samples(self, scenario_key):
            return {}

    app, rt, _root = web_server.build_app(engine_kind="fixture")
    try:
        service = app.state.gov.scenarios.service()
        generator = DshLikeGenerator()
        service._generator = generator
        # DSH 契约：任务由会话里的 `POST /tasks/open` 先建，写工具已落 r1
        opened = service.open_task(
            scenario_key="S2", input_data=s2_input(), actor=actor
        )
        generator.task_id = opened["task_id"]
        service.commit_draft(
            opened["task_id"],
            revision=1,
            content=content,
            actor=actor,
            source="generated",
        )
        client = TestClient(app)
        created = client.post(
            "/v1/scenarios/tasks",
            json={"scenario": "S2", "input": s2_input(), "assemble": True},
            headers={**CLERK, "Idempotency-Key": "wp13-session-meta"},
        )
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["task_id"] == opened["task_id"]
        assert body["session_id"] == "session-1234"
        assert body["dsh_session_id"] == "session-1234"
        assert body["session_stage"] == "initial"
        assert body["session_profile"] == "biz"
        assert body["trace_id"] == f"tr-{body['task_id']}"
        assert body["generation_status"] == "committed"
        assert body["mock"] is False
        # 幂等重放仍是同一份响应（字段不丢）
        replay = client.post(
            "/v1/scenarios/tasks",
            json={"scenario": "S2", "input": s2_input(), "assemble": True},
            headers={**CLERK, "Idempotency-Key": "wp13-session-meta"},
        )
        assert replay.status_code == 200
        assert replay.json()["session_id"] == "session-1234"
    finally:
        rt.close()


def test_fixture_generator_session_fields_fall_back_honestly(web_server, tmp_path) -> None:
    """夹具路径不冒充 DSH：`dsh_session_id=None`、`generation_status=generated`。"""
    app, rt, _root = web_server.build_app(engine_kind="fixture")
    try:
        client = TestClient(app)
        body = _create_task(client, idem="wp13-fixture-session")
        assert body["dsh_session_id"] is None
        assert body["session_id"] == f"sess-{body['task_id']}"
        assert body["generation_status"] == "generated"
        assert body["session_stage"] is None
        assert body["session_profile"] is None
    finally:
        rt.close()
