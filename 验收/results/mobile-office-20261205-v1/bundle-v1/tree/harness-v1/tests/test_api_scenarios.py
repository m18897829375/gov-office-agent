"""C3 验收：场景 API + openapi 契约 + 旧端不变 + 403/409/422 语义。"""

from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path

import pytest

from gov_harness.cli import build_runtime
from gov_harness.models import FakeClock, SeqIdGen
from gov_harness.trajectory import read_trajectory

from api.app import DEFERRED_APPROVAL_PATHS, create_app
from api.scenarios import SCENARIO_PATHS, ScenarioOptions
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.generator import FixtureGenerator, GenerationResult

from api_helpers import KEYS, bearer, make_client

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "scenarios" / "e2e" / "fixtures"
COMMITTED_OPENAPI = ROOT / "api" / "openapi.json"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
@pytest.fixture()
def srt(tmp_path):
    rt = build_runtime(
        tmp_path / "srt",
        clock=FakeClock(datetime(2026, 11, 27, 9, 0, 0)),
        ids=SeqIdGen(),
        policy_path=SCENARIO_POLICY,
    )
    yield rt
    rt.close()


def make_scenario_client(rt, generator=None):
    return make_client(
        rt,
        scenario_options=ScenarioOptions(
            generator=generator if generator is not None else FixtureGenerator()
        ),
    )


@pytest.fixture()
def client(srt):
    return make_scenario_client(srt)


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def s2_input() -> dict:
    return copy.deepcopy(fixture("s2_demo.json")["input"])


def s3_input() -> dict:
    return copy.deepcopy(fixture("s3_demo.json")["input"])


def s1_input() -> dict:
    return copy.deepcopy(fixture("s1_demo.json")["input"])


def create(
    client,
    scenario: str,
    input_data: dict,
    *,
    key: str = "clerk-key",
    idem: str = "idem-1",
    submit: bool = False,
    assemble: bool = True,
):
    return client.post(
        "/v1/scenarios/tasks",
        json={
            "scenario": scenario,
            "input": input_data,
            "submit": submit,
            "assemble": assemble,
        },
        headers={**bearer(key), "Idempotency-Key": idem},
    )


def detail(client, task_id: str, key: str = "clerk-key") -> dict:
    resp = client.get(f"/v1/scenarios/tasks/{task_id}", headers=bearer(key))
    assert resp.status_code == 200, resp.text
    return resp.json()


def submit(client, task_id: str, key: str = "clerk-key") -> dict:
    resp = client.post(f"/v1/scenarios/tasks/{task_id}/submit", headers=bearer(key))
    assert resp.status_code == 200, resp.text
    return resp.json()


def pending_id(client, task_id: str, key: str = "reviewer-key") -> str:
    view = detail(client, task_id, key)
    pending = view.get("pending_review")
    assert pending is not None, view
    return pending["id"]


class BadCitationGenerator(FixtureGenerator):
    """S1 引用核验失败：批准必须被 409 拦下。"""

    def generate(self, **kwargs):  # type: ignore[override]
        result = super().generate(**kwargs)
        if kwargs.get("scenario_key") != "S1":
            return result
        output = copy.deepcopy(result.output)
        output["citation_check"] = {
            "ok": False,
            "per_citation": [
                {
                    "doc_id": "doc-pq-001",
                    "article": "第八条",
                    "article_found": True,
                    "quote_found": False,
                }
            ],
            "reason": "quote_not_verbatim",
        }
        validation = {
            "ok": False,
            "issues": [
                {"code": "citation_not_verbatim", "message": "引用未在源文档逐字命中"}
            ],
        }
        return GenerationResult(
            content=result.content,
            output=output,
            validation=validation,
            request_id=result.request_id,
            prompt_version=result.prompt_version,
            prompt_fingerprint=result.prompt_fingerprint,
            model=result.model,
            mock=result.mock,
        )


# ---------------------------------------------------------------------------
# 1. 创建 / 幂等 / 鉴权 / 契约
# ---------------------------------------------------------------------------
def test_create_idempotency_and_contract_errors(client, srt) -> None:
    no_auth = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": "S2", "input": s2_input()},
        headers={"Idempotency-Key": "idem-noauth"},
    )
    assert no_auth.status_code == 401

    no_idem = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": "S2", "input": s2_input()},
        headers=bearer("clerk-key"),
    )
    assert no_idem.status_code == 400
    assert no_idem.json()["error"]["code"] == "invalid_request"

    first = create(client, "S2", s2_input(), idem="idem-create")
    assert first.status_code == 201, first.text
    body = first.json()
    assert body["scenario_key"] == "S2"
    assert body["state"] == "draft"
    assert body["revision"] == 1
    assert body["model"] == "fixture"
    assert body["mock"] is True
    assert body["validation"]["ok"] is True
    task_id = body["task_id"]

    replay = create(client, "S2", s2_input(), idem="idem-create")
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("Idempotent-Replay") == "true"
    assert replay.json()["task_id"] == task_id

    conflict = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": "S2", "input": s2_input(), "title": "不同 body"},
        headers={**bearer("clerk-key"), "Idempotency-Key": "idem-create"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_conflict"

    bad_scenario = create(client, "S9", s2_input(), idem="idem-bad-scenario")
    assert bad_scenario.status_code == 400
    assert bad_scenario.json()["error"]["code"] == "invalid_request"

    missing_input = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": "S2"},
        headers={**bearer("clerk-key"), "Idempotency-Key": "idem-missing-input"},
    )
    assert missing_input.status_code == 400

    broken = s2_input()
    del broken["elements"]["main_recipient"]
    invalid = create(client, "S2", broken, idem="idem-invalid")
    assert invalid.status_code == 422, invalid.text
    assert invalid.json()["error"]["code"] == "schema_invalid"

    bad_sla = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": "S2", "input": s2_input(), "sla_hours": "abc"},
        headers={**bearer("clerk-key"), "Idempotency-Key": "idem-bad-sla"},
    )
    assert bad_sla.status_code == 400


# ---------------------------------------------------------------------------
# 2. 列表 / 详情 / revision / diff
# ---------------------------------------------------------------------------
def test_list_detail_revision_diff(client, srt) -> None:
    created = create(client, "S2", s2_input(), idem="idem-view", assemble=True)
    assert created.status_code == 201, created.text
    task_id = created.json()["task_id"]

    mine = client.get("/v1/scenarios/tasks", headers=bearer("clerk-key"))
    assert mine.status_code == 200
    assert mine.json()["total"] == 1
    assert mine.json()["items"][0]["id"] == task_id

    reviewer_list = client.get("/v1/scenarios/tasks", headers=bearer("reviewer-key"))
    assert reviewer_list.status_code == 200
    assert reviewer_list.json()["total"] == 1

    other = client.get("/v1/scenarios/tasks", headers=bearer("internal-clerk-key"))
    assert other.status_code == 200
    assert other.json()["total"] == 0

    view = detail(client, task_id)
    assert view["state"] == "draft"
    assert view["current_revision"] == 1
    assert view["head"]["content"] == fixture("s2_demo.json")["sample_output"]["draft_md"]
    assert view["scenario_name"] == "公文初稿"
    assert view["control"]["status"] == "running"
    assert "submit" in view["allowed_actions"]

    rev = client.get(
        f"/v1/scenarios/tasks/{task_id}/revisions/1", headers=bearer("clerk-key")
    )
    assert rev.status_code == 200
    assert rev.json()["content"] == view["head"]["content"]

    diff = client.get(
        f"/v1/scenarios/tasks/{task_id}/diff?from=1&to=1",
        headers=bearer("clerk-key"),
    )
    assert diff.status_code == 200
    assert diff.json()["unified"] == ""
    assert diff.json()["stats"] == {"added": 0, "removed": 0}

    missing_rev = client.get(
        f"/v1/scenarios/tasks/{task_id}/revisions/9", headers=bearer("clerk-key")
    )
    assert missing_rev.status_code == 404
    missing_task = client.get(
        "/v1/scenarios/tasks/task-9999", headers=bearer("clerk-key")
    )
    assert missing_task.status_code == 404
    forbidden = client.get(
        f"/v1/scenarios/tasks/{task_id}", headers=bearer("internal-clerk-key")
    )
    assert forbidden.status_code == 403


# ---------------------------------------------------------------------------
# 3. 提交 / 队列 / 自审 / 非审核角色
# ---------------------------------------------------------------------------
def test_submit_queue_self_review_and_roles(client, srt) -> None:
    created = create(client, "S2", s2_input(), idem="idem-submit", assemble=True)
    task_id = created.json()["task_id"]
    submitted = submit(client, task_id)
    assert submitted["state"] == "pending_review"
    review_id = submitted["review_id"]
    assert review_id

    queue = client.get("/v1/scenarios/reviews", headers=bearer("reviewer-key"))
    assert queue.status_code == 200
    assert queue.json()["total"] == 1
    assert queue.json()["items"][0]["review_id"] == review_id

    clerk_queue = client.get("/v1/scenarios/reviews", headers=bearer("clerk-key"))
    assert clerk_queue.status_code == 403
    assert clerk_queue.json()["error"]["code"] == "policy_denied"

    admin_queue = client.get("/v1/scenarios/reviews", headers=bearer("admin-key"))
    assert admin_queue.status_code == 200
    assert admin_queue.json()["total"] == 1

    # 自审：用 reviewer 身份起草，再用同一 reviewer 批准
    self_created = create(
        client,
        "S2",
        s2_input(),
        key="reviewer-key",
        idem="idem-self",
        assemble=True,
    )
    assert self_created.status_code == 201, self_created.text
    self_task = self_created.json()["task_id"]
    self_submit = submit(client, self_task, key="reviewer-key")
    self_decision = client.post(
        f"/v1/scenarios/reviews/{self_submit['review_id']}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert self_decision.status_code == 403
    error = self_decision.json()["error"]
    assert error["code"] == "policy_denied"
    assert error["details"]["reason"] == "self_review_denied"

    # 非审核角色不能决定
    non_reviewer = client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={"decision": "approve"},
        headers=bearer("internal-clerk-key"),
    )
    assert non_reviewer.status_code == 403


# ---------------------------------------------------------------------------
# 4. 驳回 → 修订 → 批准 → 定稿；写调用 1:1；旧端点可用
# ---------------------------------------------------------------------------
def test_reject_revise_approve_finalize_and_evidence(client, srt) -> None:
    created = create(
        client, "S2", s2_input(), idem="idem-flow", assemble=True
    )
    assert created.status_code == 201, created.text
    task_id = created.json()["task_id"]
    assert created.json()["validation"]["ok"] is True

    submitted = submit(client, task_id)
    first_review = submitted["review_id"]
    rejected = client.post(
        f"/v1/scenarios/reviews/{first_review}/decide",
        json={
            "decision": "reject",
            "reason_code": "要素缺失",
            "reason_text": "请核实联系人是否为本次经办人",
        },
        headers=bearer("reviewer-key"),
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["state"] == "rejected"
    assert detail(client, task_id)["state"] == "rejected"

    revised = client.post(
        f"/v1/scenarios/tasks/{task_id}/revise",
        json={"mode": "regenerate"},
        headers=bearer("clerk-key"),
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["revision"] == 2
    assert revised.json()["parent_revision"] == 1
    assert revised.json()["state"] == "draft"
    assert revised.json()["validation"]["ok"] is True

    second = submit(client, task_id)
    second_review = second["review_id"]
    assert second_review != first_review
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
    final_body = finalized.json()
    assert final_body["state"] == "final"
    assert final_body["final_revision"] == 2
    assert final_body["final_artifact"]["path"].endswith("final.md")
    final_file = srt.root / final_body["final_artifact"]["path"]
    assert final_file.is_file()
    assert "联系人：王××" in final_file.read_text(encoding="utf-8")

    view = detail(client, task_id)
    assert view["state"] == "final"
    assert view["control"]["status"] == "completed"

    # 一次写工具调用 = 1 行 tool_calls + 1 条 kind=tool_call 轨迹
    rows = srt.store.list_tool_calls(task_id=task_id)
    rows = [r for r in rows if r["tool"] == "scenario.write_artifact"]
    assert len(rows) == 3  # r1 draft + r2 draft + final
    records = read_trajectory(srt.trajectory.path, task_id=task_id)
    tool_records = [r for r in records if r["kind"] == "tool_call"]
    assert len(tool_records) == 3
    assert all(r["tool"] == "scenario.write_artifact" for r in tool_records)
    assert any(r["kind"] == "review" and r["tool"] == "review.decide" for r in records)

    # review 审计链
    audit = client.get(
        f"/v1/scenarios/audit?task_id={task_id}", headers=bearer("clerk-key")
    )
    assert audit.status_code == 200
    assert audit.headers.get("X-Chain-Ok") == "true"
    assert "review.decided" in audit.text
    assert "task.finalized" in audit.text

    # 既有端点对场景任务仍可用
    old_task = client.get(f"/v1/tasks/{task_id}", headers=bearer("clerk-key"))
    assert old_task.status_code == 200
    old_traj = client.get(
        f"/v1/tasks/{task_id}/trajectory", headers=bearer("clerk-key")
    )
    assert old_traj.status_code == 200
    old_audit = client.get(
        f"/v1/audit/export?task_id={task_id}", headers=bearer("clerk-key")
    )
    assert old_audit.status_code == 200
    assert "tool.executed" in old_audit.text

    # SSE 快照
    events = client.get(
        f"/v1/scenarios/tasks/{task_id}/events?follow=0",
        headers=bearer("clerk-key"),
    )
    assert events.status_code == 200
    assert "event: review.decided" in events.text
    assert "event: end" in events.text


# ---------------------------------------------------------------------------
# 5. 批准幂等 / 不同审核人 409 / 未批准先定稿
# ---------------------------------------------------------------------------
def test_approve_idempotent_and_conflicts(client, srt) -> None:
    created = create(client, "S2", s2_input(), idem="idem-idem", assemble=True)
    task_id = created.json()["task_id"]
    submitted = submit(client, task_id)
    review_id = submitted["review_id"]

    first = client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert first.status_code == 200
    second = client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert second.status_code == 200
    assert second.json()["idempotent_replay"] is True
    assert second.json()["state"] == "approved"

    finalized = client.post(
        f"/v1/scenarios/tasks/{task_id}/finalize", headers=bearer("clerk-key")
    )
    assert finalized.status_code == 200
    third = client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert third.status_code == 200
    assert third.json()["state"] == "final"
    assert third.json()["final_revision"] == 1

    other = create(client, "S2", s2_input(), idem="idem-other", assemble=True)
    other_task = other.json()["task_id"]
    other_review = submit(client, other_task)["review_id"]
    client.post(
        f"/v1/scenarios/reviews/{other_review}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    conflict = client.post(
        f"/v1/scenarios/reviews/{other_review}/decide",
        json={"decision": "approve"},
        headers=bearer("admin-key"),
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "state_conflict"

    pending = create(client, "S2", s2_input(), idem="idem-before", assemble=True)
    pending_task = pending.json()["task_id"]
    submit(client, pending_task)
    early = client.post(
        f"/v1/scenarios/tasks/{pending_task}/finalize", headers=bearer("clerk-key")
    )
    assert early.status_code == 409


# ---------------------------------------------------------------------------
# 6. 回退 + 手工修订
# ---------------------------------------------------------------------------
def test_restore_and_manual_revise(client, srt) -> None:
    created = create(client, "S2", s2_input(), idem="idem-restore", assemble=True)
    task_id = created.json()["task_id"]
    r1_content = created.json()["content"]

    manual = client.post(
        f"/v1/scenarios/tasks/{task_id}/revise",
        json={"mode": "manual", "content": "手工修订稿"},
        headers=bearer("clerk-key"),
    )
    assert manual.status_code == 200, manual.text
    assert manual.json()["revision"] == 2
    assert manual.json()["source"] == "manual"

    restored = client.post(
        f"/v1/scenarios/tasks/{task_id}/restore",
        json={"revision": 1},
        headers=bearer("clerk-key"),
    )
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert body["revision"] == 3
    assert body["parent_revision"] == 1
    assert body["restored_from"] == 2
    assert body["state"] == "draft"
    assert body["content"] == r1_content

    view = detail(client, task_id)
    revisions = {r["revision"]: r for r in view["revisions"]}
    assert revisions[3]["parent_revision"] == 1
    assert revisions[3]["restored_from"] == 2
    assert revisions[3]["content_digest"] == revisions[1]["content_digest"]
    audit = client.get(
        f"/v1/scenarios/audit?task_id={task_id}", headers=bearer("clerk-key")
    )
    assert "revision.restored" in audit.text

    # 手工修订仅 S2
    s1 = create(client, "S1", s1_input(), idem="idem-s1-manual", assemble=True)
    s1_task = s1.json()["task_id"]
    manual_s1 = client.post(
        f"/v1/scenarios/tasks/{s1_task}/revise",
        json={"mode": "manual", "content": "x"},
        headers=bearer("clerk-key"),
    )
    assert manual_s1.status_code == 400


# ---------------------------------------------------------------------------
# 7. S1 引用门禁
# ---------------------------------------------------------------------------
def test_s1_citation_gate_blocks_approve(srt) -> None:
    client = make_scenario_client(srt, generator=BadCitationGenerator())
    created = create(client, "S1", s1_input(), idem="idem-s1-bad", assemble=True)
    assert created.status_code == 201, created.text
    task_id = created.json()["task_id"]
    submitted = submit(client, task_id)

    blocked = client.post(
        f"/v1/scenarios/reviews/{submitted['review_id']}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert blocked.status_code == 409, blocked.text
    error = blocked.json()["error"]
    assert error["code"] == "state_conflict"
    assert error["details"]["reason"] == "citation_check_failed"
    assert detail(client, task_id)["state"] == "pending_review"

    rejected = client.post(
        f"/v1/scenarios/reviews/{submitted['review_id']}/decide",
        json={"decision": "reject", "reason_code": "引用不实"},
        headers=bearer("reviewer-key"),
    )
    assert rejected.status_code == 200
    assert rejected.json()["state"] == "rejected"
    audit = client.get(
        f"/v1/scenarios/audit?task_id={task_id}", headers=bearer("clerk-key")
    )
    assert "review.gate_blocked" in audit.text


def test_s1_good_citations_can_approve(client) -> None:
    created = create(client, "S1", s1_input(), idem="idem-s1-good", assemble=True)
    task_id = created.json()["task_id"]
    submitted = submit(client, task_id)
    approved = client.post(
        f"/v1/scenarios/reviews/{submitted['review_id']}/decide",
        json={"decision": "approve"},
        headers=bearer("reviewer-key"),
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["state"] == "approved"


def test_s1_previous_validation_cannot_approve_an_unquoted_measure(srt):
    from dataclasses import replace

    class PreviousDraft(FixtureGenerator):
        def generate(self, **kwargs):
            draft = super().generate(**kwargs)
            quote = draft.output["citations"][0]["quote"]
            content = f"# 政策法规问答\n\n一是{quote}\n二是设立不需申请的奖励。"
            return replace(draft, content=content)

    client = make_scenario_client(srt, generator=PreviousDraft())
    task_id = create(client, "S1", s1_input()).json()["task_id"]
    submitted = submit(client, task_id)
    blocked = client.post(f"/v1/scenarios/reviews/{submitted['review_id']}/decide",
                          json={"decision": "approve"}, headers=bearer("reviewer-key"))
    assert blocked.status_code == 409
    assert "claim_evidence" in blocked.text
    assert detail(client, task_id)["state"] == "pending_review"


def test_s1_legacy_refusal_with_extra_penalty_is_blocked_at_approval(srt):
    from dataclasses import replace

    class PreviousRefusal(FixtureGenerator):
        def generate(self, **kwargs):
            draft = super().generate(**kwargs)
            content = "# 政策法规问答\n\n材料未说明，罚款500元。"
            output = {**draft.output, "answer_md": content, "refused": True, "citations": [],
                      "citation_check": {"ok": True, "per_citation": [], "reason": "refused"}}
            return replace(draft, content=content, output=output)

    client = make_scenario_client(srt, generator=PreviousRefusal())
    task_id = create(client, "S1", s1_input()).json()["task_id"]
    review = submit(client, task_id)
    blocked = client.post(f"/v1/scenarios/reviews/{review['review_id']}/decide",
                          json={"decision": "approve"}, headers=bearer("reviewer-key"))
    assert blocked.status_code == 409 and "refusal_evidence" in blocked.text
    assert detail(client, task_id)["state"] == "pending_review"


# ---------------------------------------------------------------------------
# 8. meta / samples / SSE Last-Event-ID
# ---------------------------------------------------------------------------
def test_meta_samples_and_sse_cursor(client) -> None:
    meta = client.get("/v1/scenarios/meta", headers=bearer("clerk-key"))
    assert meta.status_code == 200
    body = meta.json()
    assert [s["key"] for s in body["scenarios"]] == ["S1", "S2", "S3"]
    assert "要素缺失" in body["reason_codes"]
    assert body["engine"]["mock"] is True
    assert body["me"]["user_id"] == "clerk-01"

    sample = client.get("/v1/scenarios/samples/S2", headers=bearer("clerk-key"))
    assert sample.status_code == 200
    assert sample.json()["input"]["doc_type"] == "通知"

    created = create(client, "S2", s2_input(), idem="idem-sse", assemble=True)
    task_id = created.json()["task_id"]
    submit(client, task_id)
    first = client.get(
        f"/v1/scenarios/tasks/{task_id}/events?follow=0",
        headers=bearer("clerk-key"),
    )
    assert first.status_code == 200
    ids = [
        int(line[4:])
        for line in first.text.splitlines()
        if line.startswith("id: ")
    ]
    assert ids and ids == sorted(ids)
    last = ids[-1] if ids else 0
    second = client.get(
        f"/v1/scenarios/tasks/{task_id}/events?follow=0",
        headers={**bearer("clerk-key"), "Last-Event-ID": "1"},
    )
    assert second.status_code == 200
    second_ids = [
        int(line[4:])
        for line in second.text.splitlines()
        if line.startswith("id: ")
    ]
    assert all(value > 1 for value in second_ids)
    assert len(second_ids) <= len(ids)

    bad = client.get(
        f"/v1/scenarios/tasks/{task_id}/events?follow=0",
        headers={**bearer("clerk-key"), "Last-Event-ID": "abc"},
    )
    assert bad.status_code == 400


# ---------------------------------------------------------------------------
# 9. S3 / S1 创建与旧端点 smoke
# ---------------------------------------------------------------------------
def test_s3_and_s1_create_and_old_endpoints(client) -> None:
    s3 = create(client, "S3", s3_input(), idem="idem-s3", assemble=True)
    assert s3.status_code == 201, s3.text
    assert s3.json()["scenario_key"] == "S3"
    assert s3.json()["validation"]["ok"] is True
    s3_task = s3.json()["task_id"]

    s1 = create(client, "S1", s1_input(), idem="idem-s1", assemble=True)
    assert s1.status_code == 201, s1.text
    assert s1.json()["scenario_key"] == "S1"
    s1_task = s1.json()["task_id"]

    for task_id, scenario_name in ((s3_task, "minutes"), (s1_task, "policy_qa")):
        old = client.get(f"/v1/tasks/{task_id}", headers=bearer("clerk-key"))
        assert old.status_code == 200
        assert old.json()["scenario"] == scenario_name
        traj = client.get(
            f"/v1/tasks/{task_id}/trajectory", headers=bearer("clerk-key")
        )
        assert traj.status_code == 200
        assert traj.text.strip()

    health = client.get("/v1/healthz")
    assert health.status_code == 200
    models = client.get("/v1/models", headers=bearer("clerk-key"))
    assert models.status_code == 200
    created = client.post(
        "/v1/tasks",
        json={"scenario": "policy_qa"},
        headers={**bearer("clerk-key"), "Idempotency-Key": "idem-old-task"},
    )
    assert created.status_code == 201
    got = client.get(
        f"/v1/tasks/{created.json()['id']}", headers=bearer("clerk-key")
    )
    assert got.status_code == 200


# ---------------------------------------------------------------------------
# 10. 参数/权限错误
# ---------------------------------------------------------------------------
def test_validation_and_permission_errors(client) -> None:
    limited = client.get(
        "/v1/scenarios/tasks?limit=0", headers=bearer("clerk-key")
    )
    assert limited.status_code == 400
    bad_filter = client.get(
        "/v1/scenarios/tasks?scenario=ZZ", headers=bearer("clerk-key")
    )
    assert bad_filter.status_code == 400
    bad_status = client.get(
        "/v1/scenarios/reviews?status=bogus", headers=bearer("reviewer-key")
    )
    assert bad_status.status_code == 400
    bad_sample = client.get(
        "/v1/scenarios/samples/ZZ", headers=bearer("clerk-key")
    )
    assert bad_sample.status_code == 400
    audit_all = client.get("/v1/scenarios/audit", headers=bearer("clerk-key"))
    assert audit_all.status_code == 403

    created = create(client, "S2", s2_input(), idem="idem-errors", assemble=True)
    task_id = created.json()["task_id"]
    submitted = submit(client, task_id)
    review_id = submitted["review_id"]
    missing_reason = client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={"decision": "reject"},
        headers=bearer("reviewer-key"),
    )
    assert missing_reason.status_code == 400
    bad_reason = client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={"decision": "reject", "reason_code": "乱码"},
        headers=bearer("reviewer-key"),
    )
    assert bad_reason.status_code == 400
    no_decision = client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={},
        headers=bearer("reviewer-key"),
    )
    assert no_decision.status_code == 400
    bad_restore = client.post(
        f"/v1/scenarios/tasks/{task_id}/restore",
        json={},
        headers=bearer("clerk-key"),
    )
    assert bad_restore.status_code == 400


# ---------------------------------------------------------------------------
# 11. openapi 契约：27 条 path、旧 13 条 operationId 不变
# ---------------------------------------------------------------------------
OLD_OPERATION_IDS: dict[str, tuple[str, str]] = {
    "/v1/approvals": ("get", "list_approvals_v1_approvals_get"),
    "/v1/approvals/{approval_id}/decide": (
        "post",
        "decide_approval_v1_approvals__approval_id__decide_post",
    ),
    "/v1/audit/export": ("get", "export_audit_v1_audit_export_get"),
    "/v1/healthz": ("get", "healthz_v1_healthz_get"),
    "/v1/models": ("get", "list_models_v1_models_get"),
    "/v1/tasks": ("post", "create_task_v1_tasks_post"),
    "/v1/tasks/{task_id}": ("get", "get_task_v1_tasks__task_id__get"),
    "/v1/tasks/{task_id}/cancel": ("post", "cancel_task_v1_tasks__task_id__cancel_post"),
    "/v1/tasks/{task_id}/events": ("get", "task_events_v1_tasks__task_id__events_get"),
    "/v1/tasks/{task_id}/resume": ("post", "resume_task_v1_tasks__task_id__resume_post"),
    "/v1/tasks/{task_id}/tool-calls": (
        "post",
        "invoke_tool_v1_tasks__task_id__tool_calls_post",
    ),
    "/v1/tasks/{task_id}/trajectory": (
        "get",
        "get_trajectory_v1_tasks__task_id__trajectory_get",
    ),
    "/v1/usage": ("get", "usage_v1_usage_get"),
}


def test_openapi_contains_scenarios_and_old_paths_unchanged(client) -> None:
    committed = json.loads(COMMITTED_OPENAPI.read_text(encoding="utf-8"))
    runtime = client.get("/openapi.json").json()
    assert committed["info"]["version"] == runtime["info"]["version"]
    assert set(committed["paths"]) == set(runtime["paths"])
    # E193 追加人工裁决通道 3 条 path（/v1/approvals/deferred*），其余不变
    assert len(committed["paths"]) == 13 + len(SCENARIO_PATHS) + len(DEFERRED_APPROVAL_PATHS)
    for path in SCENARIO_PATHS:
        assert path in committed["paths"], path
        assert path in runtime["paths"], path
    for path, (method, operation_id) in OLD_OPERATION_IDS.items():
        assert committed["paths"][path][method]["operationId"] == operation_id
        assert runtime["paths"][path][method]["operationId"] == operation_id

