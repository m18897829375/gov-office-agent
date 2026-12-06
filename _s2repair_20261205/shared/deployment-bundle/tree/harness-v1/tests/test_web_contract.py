"""C4 验收：最小 UI 的静态契约 + UI 调用的端点契约（无浏览器）。"""

from __future__ import annotations

import importlib.util
import json
import re
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gov_harness.cli import build_runtime
from gov_harness.models import FakeClock, SeqIdGen

from api.app import create_app
from api.scenarios import DEFERRED_APPROVAL_PATHS, SCENARIO_PATHS, ScenarioOptions
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.generator import FixtureGenerator

from api_helpers import KEYS, bearer, make_client

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
SCRIPTS = ROOT / "scripts"
FIXTURES = ROOT / "scenarios" / "e2e" / "fixtures"
OPENAPI = ROOT / "api" / "openapi.json"

UI_ENDPOINTS = (
    "/v1/scenarios/tasks",
    "/v1/scenarios/tasks/{task_id}",
    "/v1/scenarios/tasks/{task_id}/revisions/{revision}",
    "/v1/scenarios/tasks/{task_id}/diff",
    "/v1/scenarios/tasks/{task_id}/submit",
    "/v1/scenarios/tasks/{task_id}/revise",
    "/v1/scenarios/tasks/{task_id}/restore",
    "/v1/scenarios/tasks/{task_id}/finalize",
    "/v1/scenarios/tasks/{task_id}/events",
    "/v1/scenarios/reviews",
    "/v1/scenarios/reviews/{review_id}/decide",
    "/v1/scenarios/audit",
    "/v1/scenarios/meta",
    "/v1/scenarios/samples/{scenario_key}",
    "/v1/tasks/{task_id}/trajectory",
    "/v1/audit/export",
)


@pytest.fixture()
def srt(tmp_path):
    rt = build_runtime(
        tmp_path / "web-rt",
        clock=FakeClock(datetime(2026, 11, 27, 9, 0, 0)),
        ids=SeqIdGen(),
        policy_path=SCENARIO_POLICY,
    )
    yield rt
    rt.close()


@pytest.fixture()
def client(srt):
    return make_client(
        srt,
        scenario_options=ScenarioOptions(generator=FixtureGenerator()),
    )


def s2_input() -> dict:
    return json.loads((FIXTURES / "s2_demo.json").read_text(encoding="utf-8"))["input"]


def test_static_files_exist_and_reference_each_other() -> None:
    for name in ("index.html", "task.html", "app.js", "style.css", "README.md"):
        path = WEB / name
        assert path.is_file(), f"missing {name}"
        assert path.stat().st_size > 0, f"empty {name}"

    index = (WEB / "index.html").read_text(encoding="utf-8")
    task = (WEB / "task.html").read_text(encoding="utf-8")
    app_js = (WEB / "app.js").read_text(encoding="utf-8")
    readme = (WEB / "README.md").read_text(encoding="utf-8")

    for token in ("app.js", "style.css", "key-select", "scenario-select", "create-form", "tasks-table", "queue-table"):
        assert token in index, f"index.html missing {token}"
    for token in ("app.js", "tabs", "reject-dialog", "revisions-table", "reviews-table", "task-head", "actions"):
        assert token in task, f"task.html missing {token}"
    for token in (
        "/v1/scenarios/tasks",
        "/v1/scenarios/reviews",
        "/v1/scenarios/meta",
        "/v1/scenarios/samples",
        "/v1/scenarios/audit",
        "/events",
        "follow=1",
        "Authorization",
        "/v1/tasks/",
        "/v1/audit/export",
    ):
        assert token in app_js, f"app.js missing {token}"
    assert "tool-calls" not in app_js
    assert "danger-full-access" not in app_js
    assert "tool-calls" not in index and "tool-calls" not in task
    assert "danger-full-access" not in index and "danger-full-access" not in task

    assert "第 1 步" in readme and "第 2 步" in readme and "第 3 步" in readme
    assert "review_audit.jsonl" in readme
    assert "3082" in readme

    run_web = (SCRIPTS / "run_web.ps1").read_text(encoding="utf-8")
    assert "3082" in run_web
    assert "web_server.py" in run_web
    assert "GOV_API_KEYS" in run_web
    assert "3080" not in run_web and "3081" not in run_web
    assert "danger-full-access" not in run_web


def test_ui_endpoints_exist_in_openapi() -> None:
    spec = json.loads(OPENAPI.read_text(encoding="utf-8"))
    paths = set(spec["paths"])
    for path in UI_ENDPOINTS:
        assert path in paths, f"openapi missing UI endpoint {path}"
    for path in SCENARIO_PATHS:
        assert path in paths
    assert len(paths) == 13 + len(SCENARIO_PATHS) + len(DEFERRED_APPROVAL_PATHS)


def test_web_server_mounts_static_and_api(tmp_path, monkeypatch) -> None:
    module_path = SCRIPTS / "web_server.py"
    spec = importlib.util.spec_from_file_location("web_server_c4_under_test", module_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    monkeypatch.setenv("GOV_SCENARIO_RUN_ROOT", str(tmp_path / "web-run"))
    # WP13-B1：`build_app` 的产品默认引擎已改为 dsh；测试必须**显式**要夹具引擎，
    # 否则会静默落到 dsh 路径（不启动 DSH，但 engine.mock 不再是 true）。
    app, rt, run_root = module.build_app(port=3082, engine_kind="fixture")
    try:
        client = TestClient(app)
        assert client.get("/").status_code == 200
        assert "政务业务闭环" in client.get("/").text
        assert client.get("/app.js").status_code == 200
        assert client.get("/style.css").status_code == 200
        assert client.get("/v1/healthz").status_code == 200

        meta = client.get(
            "/v1/scenarios/meta", headers={"Authorization": "Bearer clerk-key"}
        )
        assert meta.status_code == 200
        assert meta.json()["engine"]["mock"] is True
    finally:
        rt.close()


def test_ui_mock_flow_end_to_end(client, srt) -> None:
    created = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": "S2", "input": s2_input(), "assemble": False},
        headers={**bearer("clerk-key"), "Idempotency-Key": "idem-ui-flow"},
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["task_id"]
    assert created.json()["mock"] is True
    assert created.json()["validation"]["ok"] is False

    submitted = client.post(
        f"/v1/scenarios/tasks/{task_id}/submit", headers=bearer("clerk-key")
    )
    assert submitted.status_code == 200
    review_id = submitted.json()["review_id"]

    queue = client.get("/v1/scenarios/reviews", headers=bearer("reviewer-key"))
    assert queue.status_code == 200
    assert queue.json()["total"] == 1
    assert queue.json()["items"][0]["review_id"] == review_id

    rejected = client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={
            "decision": "reject",
            "reason_code": "要素缺失",
            "reason_text": "缺少标准联系方式块",
        },
        headers=bearer("reviewer-key"),
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["state"] == "rejected"

    revised = client.post(
        f"/v1/scenarios/tasks/{task_id}/revise",
        json={"mode": "regenerate"},
        headers=bearer("clerk-key"),
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["revision"] == 2
    assert revised.json()["parent_revision"] == 1

    second = client.post(
        f"/v1/scenarios/tasks/{task_id}/submit", headers=bearer("clerk-key")
    )
    assert second.status_code == 200
    second_review = second.json()["review_id"]

    approved = client.post(
        f"/v1/scenarios/reviews/{second_review}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "approved"

    finalized = client.post(
        f"/v1/scenarios/tasks/{task_id}/finalize", headers=bearer("clerk-key")
    )
    assert finalized.status_code == 200, finalized.text
    assert finalized.json()["state"] == "final"

    detail = client.get(
        f"/v1/scenarios/tasks/{task_id}", headers=bearer("clerk-key")
    )
    assert detail.status_code == 200
    assert detail.json()["state"] == "final"
    assert detail.json()["head"]["content"]

    audit = client.get(
        f"/v1/scenarios/audit?task_id={task_id}", headers=bearer("clerk-key")
    )
    assert audit.status_code == 200
    assert audit.headers.get("X-Chain-Ok") == "true"
    assert "review.decided" in audit.text
    assert "task.finalized" in audit.text

    events = client.get(
        f"/v1/scenarios/tasks/{task_id}/events?follow=0",
        headers=bearer("clerk-key"),
    )
    assert events.status_code == 200
    assert "event: review.decided" in events.text
    assert "event: end" in events.text

    meta = client.get("/v1/scenarios/meta", headers=bearer("clerk-key"))
    assert meta.status_code == 200
    assert meta.json()["engine"]["mock"] is True

    sample = client.get("/v1/scenarios/samples/S2", headers=bearer("clerk-key"))
    assert sample.status_code == 200
    assert sample.json()["input"]["doc_type"] == "通知"


def test_web_readme_and_script_do_not_suggest_bypass() -> None:
    readme = (WEB / "README.md").read_text(encoding="utf-8")
    assert "任意工具执行" in readme
    assert "danger-full-access" in readme  # 只作为“不做”列出
    assert "3080" in readme and "3081" in readme  # 只作为“避开”列出

