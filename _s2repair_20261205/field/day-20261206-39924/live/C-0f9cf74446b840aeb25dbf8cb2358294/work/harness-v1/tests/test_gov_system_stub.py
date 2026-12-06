#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-02 ④：公文/会议集成样板（接口级）测试。

- 本地 JSON 落盘：幂等键（同键同请求重放 / 同键异请求冲突）、版本、verify 读回；
- 篡改检测：直接改磁盘上的 `content`，`verify_document` 必须 `ok=False`；
- S2 端到端：场景 API 产出初稿正文 → `submit_document()` 回写 → 读回校验；
- S3 端到端：场景 API 产出纪要 → `link_meeting()` 关联（可挂已回写公文）→ 读回校验；
- HTTP 后端：只换 `base_url` + `credentials`，用假传输验证请求头/幂等键与响应形状。
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from api.app import create_app
from api.scenarios import ScenarioOptions
from api_helpers import bearer, make_client
from gov_harness.cli import build_runtime
from gov_harness.models import FakeClock, SeqIdGen
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.generator import FixtureGenerator
from tools.adapters.gov_system_stub import (
    GovSystemClient,
    GovSystemConflict,
    GovSystemNotFound,
)

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "scenarios" / "e2e" / "fixtures"


def fixture_input(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))["input"]


def sha(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


@pytest.fixture()
def srt(tmp_path):
    runtime = build_runtime(
        tmp_path / "stub-rt",
        clock=FakeClock(datetime(2026, 11, 30, 9, 0, 0)),
        ids=SeqIdGen(),
        policy_path=SCENARIO_POLICY,
    )
    yield runtime
    runtime.close()


@pytest.fixture()
def client(srt):
    return make_client(
        srt,
        scenario_options=ScenarioOptions(generator=FixtureGenerator()),
    )


def create_scenario(client, scenario: str, input_data: dict, *, idem: str) -> dict:
    resp = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": scenario, "input": input_data},
        headers={**bearer("clerk-key"), "Idempotency-Key": idem},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def head_content(client, task_id: str, key: str = "clerk-key") -> str:
    resp = client.get(f"/v1/scenarios/tasks/{task_id}", headers=bearer(key))
    assert resp.status_code == 200, resp.text
    return str(resp.json()["head"]["content"])


def fixed_clock():
    return datetime(2026, 11, 30, 9, 30, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# 1. 本地 JSON：幂等 / 版本 / verify
# ---------------------------------------------------------------------------
def test_submit_document_is_persisted_and_verified(tmp_path: Path) -> None:
    stub = GovSystemClient(store_dir=tmp_path / "gov", clock=fixed_clock)
    content = "# 关于 XX 的通知\n\n正文"
    result = stub.submit_document(
        doc_id="doc-1",
        title="关于 XX 的通知",
        content=content,
        task_id="task-1",
        tenant_id="t1",
        idempotency_key="task-1:r1",
    )
    assert result["ok"] is True
    assert result["version"] == 1
    assert result["content_sha256"] == sha(content)
    assert result["submitted_at"] == "2026-11-30T09:30:00+00:00"
    assert (tmp_path / "gov" / "documents.json").is_file()

    verified = stub.verify_document("doc-1", tenant_id="t1", expected_digest=sha(content))
    assert verified["ok"] is True
    assert verified["digest_matches"] is True
    assert verified["expected_matches"] is True
    assert verified["version"] == 1


def test_idempotency_replay_and_conflict(tmp_path: Path) -> None:
    stub = GovSystemClient(store_dir=tmp_path / "gov")
    first = stub.submit_document(
        doc_id="doc-2",
        title="t",
        content="v1",
        task_id="task-2",
        tenant_id="t1",
        idempotency_key="key-1",
    )
    assert first["idempotent_replay"] is False
    replay = stub.submit_document(
        doc_id="doc-2",
        title="t",
        content="v1",
        task_id="task-2",
        tenant_id="t1",
        idempotency_key="key-1",
    )
    assert replay["idempotent_replay"] is True
    assert replay["version"] == first["version"] == 1
    with pytest.raises(GovSystemConflict):
        stub.submit_document(
            doc_id="doc-2",
            title="t",
            content="different",
            task_id="task-2",
            tenant_id="t1",
            idempotency_key="key-1",
        )


def test_resubmit_new_content_bumps_version(tmp_path: Path) -> None:
    stub = GovSystemClient(store_dir=tmp_path / "gov")
    stub.submit_document(
        doc_id="doc-3",
        title="t",
        content="v1",
        task_id="task-3",
        tenant_id="t1",
        idempotency_key="k1",
    )
    second = stub.submit_document(
        doc_id="doc-3",
        title="t",
        content="v2",
        task_id="task-3",
        tenant_id="t1",
        idempotency_key="k2",
    )
    assert second["version"] == 2
    assert stub.verify_document("doc-3", tenant_id="t1")["content_sha256"] == sha("v2")


def test_verify_detects_tampering(tmp_path: Path) -> None:
    store = tmp_path / "gov"
    stub = GovSystemClient(store_dir=store)
    stub.submit_document(
        doc_id="doc-4",
        title="t",
        content="original",
        task_id="task-4",
        tenant_id="t1",
        idempotency_key="k4",
    )
    path = store / "documents.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["documents"]["doc-4"]["content"] = "tampered on disk"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    verified = stub.verify_document("doc-4", tenant_id="t1", expected_digest=sha("original"))
    assert verified["ok"] is False
    assert verified["digest_matches"] is False
    assert verified["expected_matches"] is False


def test_tenant_isolation_on_documents(tmp_path: Path) -> None:
    stub = GovSystemClient(store_dir=tmp_path / "gov")
    stub.submit_document(
        doc_id="doc-5",
        title="t",
        content="t1 only",
        task_id="task-5",
        tenant_id="t1",
        idempotency_key="k5",
    )
    with pytest.raises(GovSystemNotFound):
        stub.verify_document("doc-5", tenant_id="t2")
    with pytest.raises(GovSystemConflict):
        stub.submit_document(
            doc_id="doc-5",
            title="t",
            content="t2 content",
            task_id="task-5",
            tenant_id="t2",
            idempotency_key="k5-t2",
        )


def test_link_meeting_requires_existing_document_in_same_tenant(tmp_path: Path) -> None:
    stub = GovSystemClient(store_dir=tmp_path / "gov")
    with pytest.raises(GovSystemNotFound):
        stub.link_meeting(
            meeting_id="m-1",
            minutes="# 纪要",
            task_id="task-6",
            tenant_id="t1",
            document_id="missing-doc",
            idempotency_key="m-key-1",
        )
    stub.submit_document(
        doc_id="doc-6",
        title="t",
        content="公文",
        task_id="task-6",
        tenant_id="t1",
        idempotency_key="k6",
    )
    linked = stub.link_meeting(
        meeting_id="m-1",
        minutes="# 会议纪要\n\n决议：同意。",
        task_id="task-6",
        tenant_id="t1",
        document_id="doc-6",
        idempotency_key="m-key-2",
    )
    assert linked["document_id"] == "doc-6"
    verified = stub.verify_meeting("m-1", tenant_id="t1")
    assert verified["ok"] is True
    assert verified["document_linked"] is True
    assert verified["digest_matches"] is True


# ---------------------------------------------------------------------------
# 2. S2 初稿回写（场景 API → stub）
# ---------------------------------------------------------------------------
def test_s2_draft_writeback_end_to_end(client, tmp_path: Path) -> None:
    created = create_scenario(client, "S2", fixture_input("s2_demo.json"), idem="idem-s2")
    task_id = created["task_id"]
    draft = head_content(client, task_id)
    assert draft.strip(), "S2 初稿正文不能为空"

    stub = GovSystemClient(store_dir=tmp_path / "gov")
    result = stub.submit_document(
        doc_id=task_id,
        title="S2 公文初稿（合成数据）",
        content=draft,
        task_id=task_id,
        tenant_id="t1",
        idempotency_key=f"{task_id}:r{created['revision']}",
        meta={"scenario": "S2", "revision": created["revision"]},
    )
    assert result["ok"] is True and result["version"] == 1

    replay = stub.submit_document(
        doc_id=task_id,
        title="S2 公文初稿（合成数据）",
        content=draft,
        task_id=task_id,
        tenant_id="t1",
        idempotency_key=f"{task_id}:r{created['revision']}",
        meta={"scenario": "S2", "revision": created["revision"]},
    )
    assert replay["idempotent_replay"] is True

    verified = stub.verify_document(task_id, tenant_id="t1", expected_digest=sha(draft))
    assert verified["ok"] is True
    assert verified["expected_matches"] is True
    assert verified["task_id"] == task_id


# ---------------------------------------------------------------------------
# 3. S3 纪要关联（场景 API → stub）
# ---------------------------------------------------------------------------
def test_s3_minutes_link_end_to_end(client, tmp_path: Path) -> None:
    created = create_scenario(client, "S3", fixture_input("s3_demo.json"), idem="idem-s3")
    task_id = created["task_id"]
    minutes = head_content(client, task_id)
    assert minutes.strip(), "S3 纪要正文不能为空"

    stub = GovSystemClient(store_dir=tmp_path / "gov")
    doc = stub.submit_document(
        doc_id=f"doc-{task_id}",
        title="S3 会议纪要（合成数据）",
        content=minutes,
        task_id=task_id,
        tenant_id="t1",
        idempotency_key=f"{task_id}:doc",
    )
    linked = stub.link_meeting(
        meeting_id=f"meeting-{task_id}",
        minutes=minutes,
        task_id=task_id,
        tenant_id="t1",
        document_id=doc["doc_id"],
        idempotency_key=f"{task_id}:meeting",
        meta={"scenario": "S3"},
    )
    assert linked["ok"] is True
    assert linked["document_id"] == doc["doc_id"]

    verified = stub.verify_meeting(f"meeting-{task_id}", tenant_id="t1", expected_digest=sha(minutes))
    assert verified["ok"] is True
    assert verified["document_linked"] is True
    assert verified["task_id"] == task_id


# ---------------------------------------------------------------------------
# 4. HTTP 后端：真实系统只换 base_url + credentials
# ---------------------------------------------------------------------------
class _FakeTransport:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.content = "远端公文正文"

    def request(self, method, url, *, headers, body, timeout):  # noqa: ANN001, ANN201
        payload = json.loads(body.decode("utf-8")) if body else None
        self.calls.append(
            {"method": method, "url": url, "headers": dict(headers), "payload": payload}
        )
        if method == "POST" and url.endswith("/documents"):
            return 201, {
                "doc_id": payload["doc_id"],
                "tenant_id": payload["tenant_id"],
                "version": 1,
                "content_sha256": sha(payload["content"]),
                "task_id": payload["task_id"],
                "submitted_at": "2026-11-30T10:00:00+00:00",
            }
        if method == "POST" and url.endswith("/meetings"):
            return 201, {
                "meeting_id": payload["meeting_id"],
                "tenant_id": payload["tenant_id"],
                "version": 1,
                "minutes_sha256": sha(payload["minutes"]),
                "task_id": payload["task_id"],
                "document_id": payload.get("document_id"),
            }
        if method == "GET" and "/documents/" in url:
            return 200, {
                "doc_id": "doc-http",
                "tenant_id": "t1",
                "version": 1,
                "task_id": "task-http",
                "content": self.content,
                "content_sha256": sha(self.content),
            }
        if method == "GET" and "/meetings/" in url:
            return 200, {
                "meeting_id": "m-http",
                "tenant_id": "t1",
                "version": 1,
                "task_id": "task-http",
                "document_id": "doc-http",
                "minutes": self.content,
                "minutes_sha256": sha(self.content),
            }
        return 404, {"message": "not found"}


def test_http_backend_uses_base_url_credentials_and_idempotency_key() -> None:
    transport = _FakeTransport()
    client = GovSystemClient(
        base_url="https://oa.example/api/",
        credentials={"token": "secret-token"},
        transport=transport,
    )
    result = client.submit_document(
        doc_id="doc-http",
        title="t",
        content="正文",
        task_id="task-http",
        tenant_id="t1",
        idempotency_key="http-key-1",
    )
    assert result["ok"] is True
    call = transport.calls[0]
    assert call["method"] == "POST"
    assert call["url"] == "https://oa.example/api/documents"
    assert call["headers"]["Authorization"] == "Bearer secret-token"
    assert call["headers"]["Idempotency-Key"] == "http-key-1"
    # 凭据不进入业务响应
    assert "secret-token" not in json.dumps(result, ensure_ascii=False)

    verified = client.verify_document("doc-http", tenant_id="t1", expected_digest=sha("正文"))
    assert verified["ok"] is True
    get_call = transport.calls[-1]
    assert get_call["url"] == "https://oa.example/api/documents/doc-http?tenant_id=t1"
    assert get_call["headers"]["Authorization"] == "Bearer secret-token"

    linked = client.link_meeting(
        meeting_id="m-http",
        minutes="纪要正文",
        task_id="task-http",
        tenant_id="t1",
        document_id="doc-http",
        idempotency_key="http-key-2",
    )
    assert linked["document_id"] == "doc-http"


def test_client_requires_store_dir_without_base_url(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        GovSystemClient()
