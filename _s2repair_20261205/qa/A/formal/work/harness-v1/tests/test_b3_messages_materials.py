"""B3 验收：业务工作台能「看到并继续 AI 会话」。

覆盖两件加性能力（都不新增任意工具执行入口、都不绕过人审）：

1. `POST /v1/scenarios/tasks/{id}/messages`：起草人给 AI 一条指令 → 新 revision；
   `draft`/`rejected`/`final` 可改，`pending_review`/`approved` 一律 **409**；
2. `POST /v1/scenarios/tasks/{id}/materials`：纯文本材料 → 写进任务输入 `references`，
   下一次 revise 带上；仅 `draft`、仅创建人、仅 S2、≤3 篇 / 每篇 ≤8000 字 / 类型白名单。

另含「会话证据」的有界视图（事件流 / 本轮指令 / 材料 / 失败 stderr），供任务详情
「AI 会话」面板与审核人使用。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gov_harness.cli import build_runtime
from gov_harness.models import FakeClock, SeqIdGen

from api.scenarios import ScenarioOptions
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.generator import FixtureGenerator
from scenarios.service import (
    INSTRUCTION_MAX_CHARS,
    MATERIAL_MAX_CHARS,
    MaterialRejected,
)

from api_helpers import bearer, make_client

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "scenarios" / "e2e" / "fixtures"


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
class RecordingGenerator:
    """记录 `generate()` 的关键字（含 B3 的 instruction / materials），再交给夹具。"""

    def __init__(self, inner: FixtureGenerator | None = None) -> None:
        self._inner = inner or FixtureGenerator()
        self.calls: list[dict] = []

    def generate(self, **kwargs):
        self.calls.append(dict(kwargs))
        return self._inner.generate(
            scenario_key=kwargs["scenario_key"],
            input_data=kwargs["input_data"],
            stage=kwargs["stage"],
            assemble=kwargs.get("assemble", True),
            feedback=kwargs.get("feedback"),
            previous=kwargs.get("previous"),
        )

    def describe(self) -> dict:
        return self._inner.describe()

    def samples(self, scenario_key: str) -> dict:
        return self._inner.samples(scenario_key)


class LegacyGenerator:
    """**没有** instruction/materials 形参的旧生成器（模拟 Fixture/Real 的签名）。"""

    def __init__(self) -> None:
        self._inner = FixtureGenerator()
        self.feedback_seen: list[str | None] = []

    def generate(
        self,
        *,
        scenario_key: str,
        input_data: dict,
        stage: str,
        assemble: bool = True,
        feedback: str | None = None,
        previous: dict | None = None,
    ):
        self.feedback_seen.append(feedback)
        return self._inner.generate(
            scenario_key=scenario_key,
            input_data=input_data,
            stage=stage,
            assemble=assemble,
            feedback=feedback,
            previous=previous,
        )

    def describe(self) -> dict:
        return self._inner.describe()

    def samples(self, scenario_key: str) -> dict:
        return self._inner.samples(scenario_key)


@pytest.fixture()
def srt(tmp_path):
    rt = build_runtime(
        tmp_path / "b3-rt",
        clock=FakeClock(datetime(2026, 12, 1, 9, 0, 0)),
        ids=SeqIdGen(),
        policy_path=SCENARIO_POLICY,
    )
    yield rt
    rt.close()


def s2_input() -> dict:
    return json.loads((FIXTURES / "s2_demo.json").read_text(encoding="utf-8"))["input"]


def s1_input() -> dict:
    return json.loads((FIXTURES / "s1_demo.json").read_text(encoding="utf-8"))["input"]


def new_client(srt, generator=None, *, dsh_root=None) -> TestClient:
    return make_client(
        srt,
        scenario_options=ScenarioOptions(
            generator=generator if generator is not None else FixtureGenerator(),
            dsh_evidence_root=dsh_root,
        ),
    )


def create_s2(client: TestClient, *, key: str = "clerk-key", idem: str = "b3-s2", **body) -> dict:
    payload = {
        "scenario": "S2",
        "input": s2_input(),
        "assemble": True,
        **body,
    }
    resp = client.post(
        "/v1/scenarios/tasks", json=payload, headers={**bearer(key), "Idempotency-Key": idem}
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def error_of(resp) -> dict:
    return resp.json()["error"]


# ---------------------------------------------------------------------------
# 1) /messages：新 revision / 状态门禁 / 返回契约
# ---------------------------------------------------------------------------
def test_messages_creates_new_revision_with_required_fields(srt) -> None:
    client = new_client(srt)
    task = create_s2(client)
    resp = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "把第三段改成三点式"},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    for field in ("task_id", "revision", "session_id", "state"):
        assert field in body, field
    assert body["task_id"] == task["task_id"]
    assert body["revision"] == 2
    assert body["parent_revision"] == 1
    assert body["state"] == "draft"
    assert body["instruction"] == "把第三段改成三点式"
    assert body["submitted"] is False
    assert body["review_id"] is None
    # 回读任务：head 已是 r2
    detail = client.get(
        f"/v1/scenarios/tasks/{task['task_id']}", headers=bearer("clerk-key")
    ).json()
    assert detail["current_revision"] == 2
    assert detail["state"] == "draft"


def test_messages_with_submit_goes_pending_review(srt) -> None:
    client = new_client(srt)
    task = create_s2(client)
    resp = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "补联系人块", "submit": True},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "pending_review"
    assert body["submitted"] is True
    assert body["review_id"]
    queue = client.get("/v1/scenarios/reviews", headers=bearer("reviewer-key")).json()
    assert queue["total"] == 1
    assert queue["items"][0]["review_id"] == body["review_id"]


def test_messages_with_invalid_revision_keeps_draft_and_returns_reason(srt) -> None:
    class UnassembledFixture(FixtureGenerator):
        def generate(self, *, instruction=None, materials=None, **kwargs):
            return super().generate(**{**kwargs, "assemble": False})

    client = new_client(srt, generator=UnassembledFixture())
    task = create_s2(client)
    response = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "仅保留已有材料", "submit": True},
        headers=bearer("clerk-key"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision"] == 2 and body["state"] == "draft"
    assert not body["submitted"] and body["review_id"] is None
    assert "validation.ok" in body["submission_error"]


def test_messages_blocked_while_pending_review_and_after_approve(srt) -> None:
    client = new_client(srt)
    task = create_s2(client, submit=True)
    resp = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "改一下"},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 409
    err = error_of(resp)
    assert err["code"] == "state_conflict"
    assert "review" in err["message"]

    review_id = client.get(
        f"/v1/scenarios/tasks/{task['task_id']}", headers=bearer("clerk-key")
    ).json()["pending_review"]["id"]
    assert (
        client.post(
            f"/v1/scenarios/reviews/{review_id}/decide",
            json={"decision": "approve"},
            headers=bearer("reviewer-key"),
        ).status_code
        == 200
    )
    after = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "改一下"},
        headers=bearer("clerk-key"),
    )
    assert after.status_code == 409
    assert error_of(after)["code"] == "state_conflict"


def test_messages_allowed_after_reject_and_from_final_new_cycle(srt) -> None:
    client = new_client(srt)
    task = create_s2(client, submit=True)
    task_id = task["task_id"]
    review_id = client.get(
        f"/v1/scenarios/tasks/{task_id}", headers=bearer("clerk-key")
    ).json()["pending_review"]["id"]
    rejected = client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={"decision": "reject", "reason_code": "要素缺失", "reason_text": "缺联系方式"},
        headers=bearer("reviewer-key"),
    )
    assert rejected.json()["state"] == "rejected"

    # rejected → 继续修改（feedback 带上驳回意见）
    revised = client.post(
        f"/v1/scenarios/tasks/{task_id}/messages",
        json={"instruction": "按驳回意见补齐联系方式"},
        headers=bearer("clerk-key"),
    )
    assert revised.status_code == 200, revised.text
    assert revised.json()["state"] == "draft"
    assert revised.json()["revision"] == 2

    # 提交 → 批准 → 定稿
    second = client.post(
        f"/v1/scenarios/tasks/{task_id}/submit", headers=bearer("clerk-key")
    )
    second_review = second.json()["review_id"]
    assert (
        client.post(
            f"/v1/scenarios/reviews/{second_review}/decide",
            json={"decision": "approve"},
            headers=bearer("reviewer-key"),
        ).json()["state"]
        == "approved"
    )
    finalized = client.post(
        f"/v1/scenarios/tasks/{task_id}/finalize", headers=bearer("clerk-key")
    )
    assert finalized.json()["state"] == "final"
    final_revision = finalized.json()["final_revision"]

    # final → 继续修改 = 新周期（旧 final 只读、final_revision 不变）
    cycle = client.post(
        f"/v1/scenarios/tasks/{task_id}/messages",
        json={"instruction": "新周期：把主送改成各乡镇"},
        headers=bearer("clerk-key"),
    )
    assert cycle.status_code == 200, cycle.text
    assert cycle.json()["state"] == "draft"
    assert cycle.json()["revision"] == final_revision + 1
    detail = client.get(f"/v1/scenarios/tasks/{task_id}", headers=bearer("clerk-key")).json()
    assert detail["final_revision"] == final_revision
    assert detail["state"] == "draft"


def test_messages_rejects_empty_or_oversize_instruction(srt) -> None:
    client = new_client(srt)
    task = create_s2(client)
    empty = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "   "},
        headers=bearer("clerk-key"),
    )
    assert empty.status_code == 400, empty.text
    assert error_of(empty)["code"] == "invalid_request"
    too_long = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "改" * (INSTRUCTION_MAX_CHARS + 1)},
        headers=bearer("clerk-key"),
    )
    assert too_long.status_code == 422, too_long.text


def test_messages_submit_is_idempotent_when_ai_already_submitted(srt) -> None:
    """DSH 契约要求"落稿后提交审批"：模型可能在会话里自己提交这一版。

    这时 `submit=true` 的意图已经满足——必须**复用那张待审单**（200 + 同一 review_id），
    不能因为"重复提交"给起草人一个 409 假失败。
    """
    from gov_harness.models import Clearance, Subject
    from scenarios.generator import GenerationResult

    client = new_client(srt)
    task = create_s2(client)
    task_id = task["task_id"]
    service = client.app.state.gov.scenarios.service()
    actor = Subject(
        user_id="clerk-01",
        tenant_id="t1",
        roles=frozenset({"clerk"}),
        clearance=Clearance.PUBLIC,
    )

    class AutoSubmitGenerator:
        """模拟 DSH 会话：修订一版 → 自己提交 → committed=True。"""

        def __init__(self) -> None:
            self.inner = FixtureGenerator()

        def generate(self, **kwargs):
            base = self.inner.generate(
                scenario_key=kwargs["scenario_key"],
                input_data=kwargs["input_data"],
                stage=kwargs["stage"],
                assemble=kwargs.get("assemble", True),
            )
            previous = kwargs.get("previous") or {}
            view = service.review.get_task(task_id, actor, include_content=True)
            written = service.review.add_revision(
                task_id,
                content=base.content,
                actor=actor,
                output=base.output,
                validation=base.validation,
                source="revised",
                parent_revision=int(view.get("current_revision") or 0) or None,
            )
            service.review.submit(task_id, actor)
            return GenerationResult(
                content=base.content,
                output=dict(base.output),
                validation=dict(base.validation),
                request_id="stub-auto-submit",
                prompt_version=base.prompt_version,
                prompt_fingerprint=base.prompt_fingerprint,
                model="dsh",
                mock=False,
                committed=True,
                task_id=task_id,
                session_id="session-stub-auto",
                session_stage="revise",
                session_profile="biz",
            )

        def describe(self) -> dict:
            return self.inner.describe()

        def samples(self, scenario_key: str) -> dict:
            return self.inner.samples(scenario_key)

    service._generator = AutoSubmitGenerator()
    resp = client.post(
        f"/v1/scenarios/tasks/{task_id}/messages",
        json={"instruction": "补联系方式", "submit": True},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "pending_review"
    assert body["submitted"] is True
    assert body["review_id"]
    detail = client.get(f"/v1/scenarios/tasks/{task_id}", headers=bearer("clerk-key")).json()
    assert detail["pending_review"]["id"] == body["review_id"]


def test_messages_requires_creator_and_visibility(srt) -> None:
    client = new_client(srt)
    task = create_s2(client)
    reviewer = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "改"},
        headers=bearer("reviewer-key"),
    )
    assert reviewer.status_code == 403
    other = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "改"},
        headers=bearer("internal-clerk-key"),
    )
    # 可见性口径与 `GET /v1/scenarios/tasks/{id}` 完全一致（C3：他人任务 403）
    assert other.status_code == 403
    assert (
        client.get(
            f"/v1/scenarios/tasks/{task['task_id']}", headers=bearer("internal-clerk-key")
        ).status_code
        == 403
    )


def test_messages_cannot_finalize_or_approve(srt) -> None:
    """「继续修改」没有定稿/批准能力：改完仍是待审稿，定稿仍被状态机拒绝。"""
    client = new_client(srt)
    task = create_s2(client)
    task_id = task["task_id"]
    resp = client.post(
        f"/v1/scenarios/tasks/{task_id}/messages",
        json={"instruction": "写完就定稿吧"},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 200
    assert resp.json()["state"] == "draft"
    finalize = client.post(f"/v1/scenarios/tasks/{task_id}/finalize", headers=bearer("clerk-key"))
    assert finalize.status_code == 409
    assert error_of(finalize)["code"] == "state_conflict"


def test_messages_is_hidden_from_openapi(srt) -> None:
    client = new_client(srt)
    paths = client.get("/openapi.json").json()["paths"]
    assert "/v1/scenarios/tasks/{task_id}/messages" not in paths
    assert "/v1/scenarios/tasks/{task_id}/materials" not in paths
    # 但运行时路由确实存在（UI 用得到）
    routes = {getattr(route, "path", "") for route in client.app.routes}
    assert "/v1/scenarios/tasks/{task_id}/messages" in routes
    assert "/v1/scenarios/tasks/{task_id}/materials" in routes


# ---------------------------------------------------------------------------
# 2) /materials：写进任务输入 references / 白名单 / 状态门禁
# ---------------------------------------------------------------------------
def test_materials_written_into_task_input_references(srt) -> None:
    client = new_client(srt)
    task = create_s2(client)
    task_id = task["task_id"]
    resp = client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "补充材料.md", "text": "第十二条 项目申报需报县政府审批。"},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["doc_id"] == "mat-001"
    assert body["total"] == 2  # S2 fixture 自带 ref-001
    names = [item["name"] for item in body["materials"]]
    assert "补充材料.md" in names
    assert body["limits"]["max_files"] == 3

    detail = client.get(f"/v1/scenarios/tasks/{task_id}", headers=bearer("clerk-key")).json()
    refs = detail["input"]["references"]
    added = [ref for ref in refs if ref["doc_id"] == "mat-001"][0]
    assert added["title"] == "补充材料.md"
    assert added["text"].startswith("第十二条")
    assert [item["doc_id"] for item in detail["materials"]] == [
        "ref-001",
        "mat-001",
    ]


def test_materials_limits_and_text_bounds(srt) -> None:
    client = new_client(srt)
    task = create_s2(client)
    task_id = task["task_id"]
    first = client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "a.md", "text": "甲"},
        headers=bearer("clerk-key"),
    )
    assert first.status_code == 200
    second = client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "b.txt", "text": "乙"},
        headers=bearer("clerk-key"),
    )
    assert second.status_code == 200
    # 已有 1（fixture）+ 2 = 3 篇；第 4 篇被拒
    third = client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "c.txt", "text": "丙"},
        headers=bearer("clerk-key"),
    )
    assert third.status_code == 400
    assert error_of(third)["details"]["reason"] == "material_limit_reached"

    # 每篇上限：正好 8000 字可收；多 1 字由请求体 schema 挡（422）
    fresh = create_s2(client, idem="b3-s2-bounds")
    exact = "字" * MATERIAL_MAX_CHARS
    ok = client.post(
        f"/v1/scenarios/tasks/{fresh['task_id']}/materials",
        json={"name": "long.txt", "text": exact},
        headers=bearer("clerk-key"),
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["materials"][-1]["chars"] == MATERIAL_MAX_CHARS
    over = client.post(
        f"/v1/scenarios/tasks/{fresh['task_id']}/materials",
        json={"name": "long.txt", "text": exact + "多"},
        headers=bearer("clerk-key"),
    )
    assert over.status_code == 422, over.text


def test_materials_type_and_encoding_whitelist(srt) -> None:
    client = new_client(srt)
    task = create_s2(client)
    task_id = task["task_id"]
    exe = client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "payload.exe", "text": "MZ"},
        headers=bearer("clerk-key"),
    )
    assert exe.status_code == 400
    assert error_of(exe)["details"]["reason"] == "material_type_denied"

    path_name = client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "..\\secret.txt", "text": "x"},
        headers=bearer("clerk-key"),
    )
    assert path_name.status_code == 400
    assert error_of(path_name)["details"]["reason"] == "material_name_invalid"

    nul = client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "a.txt", "text": "abc\u0000def"},
        headers=bearer("clerk-key"),
    )
    assert nul.status_code == 400
    assert error_of(nul)["details"]["reason"] == "material_encoding_invalid"

    blank = client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "a.txt", "text": "   "},
        headers=bearer("clerk-key"),
    )
    assert blank.status_code == 400
    assert error_of(blank)["details"]["reason"] == "material_empty"

    # 加一篇合法的 .txt（白名单内）
    ok = client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "会议记录.txt", "text": "记录正文"},
        headers=bearer("clerk-key"),
    )
    assert ok.status_code == 200, ok.text


def test_materials_only_in_draft(srt) -> None:
    client = new_client(srt)
    task = create_s2(client, submit=True)
    resp = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/materials",
        json={"name": "a.md", "text": "x"},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 409
    assert error_of(resp)["code"] == "state_conflict"


def test_materials_creator_only_and_s2_only(srt) -> None:
    client = new_client(srt)
    task = create_s2(client)
    reviewer = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/materials",
        json={"name": "a.md", "text": "x"},
        headers=bearer("reviewer-key"),
    )
    assert reviewer.status_code == 403

    s1 = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": "S1", "input": s1_input()},
        headers={**bearer("clerk-key"), "Idempotency-Key": "b3-s1"},
    )
    assert s1.status_code == 201, s1.text
    unsupported = client.post(
        f"/v1/scenarios/tasks/{s1.json()['task_id']}/materials",
        json={"name": "a.md", "text": "x"},
        headers=bearer("clerk-key"),
    )
    assert unsupported.status_code == 400
    assert error_of(unsupported)["details"]["reason"] == "material_scenario_unsupported"


def test_service_material_rejects_oversize_text_directly(srt) -> None:
    """Pydantic 先挡 8000+；服务层再挡一次（直接调用 `add_material` 也不放宽）。"""
    client = new_client(srt)
    task = create_s2(client)
    service = client.app.state.gov.scenarios.service()
    from gov_harness.models import Clearance, Subject

    actor = Subject(
        user_id="clerk-01",
        tenant_id="t1",
        roles=frozenset({"clerk"}),
        clearance=Clearance.PUBLIC,
    )
    with pytest.raises(MaterialRejected) as excinfo:
        service.add_material(
            task["task_id"], actor, name="a.txt", text="字" * (MATERIAL_MAX_CHARS + 1)
        )
    assert excinfo.value.reason == "material_too_large"


# ---------------------------------------------------------------------------
# 3) 指令/材料真的进了生成器（对 DSH 路径是同一条 `generate()` 入口）
# ---------------------------------------------------------------------------
def test_instruction_and_materials_forwarded_to_generator(srt) -> None:
    generator = RecordingGenerator()
    client = new_client(srt, generator)
    task = create_s2(client)
    task_id = task["task_id"]
    client.post(
        f"/v1/scenarios/tasks/{task_id}/materials",
        json={"name": "补充材料.md", "text": "第十条 材料正文"},
        headers=bearer("clerk-key"),
    )
    resp = client.post(
        f"/v1/scenarios/tasks/{task_id}/messages",
        json={"instruction": "把第三段改成三点式"},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 200, resp.text
    revise_call = generator.calls[-1]
    assert revise_call["stage"] == "revise"
    assert revise_call["instruction"] == "把第三段改成三点式"
    material_ids = [item["doc_id"] for item in revise_call["materials"]]
    assert "mat-001" in material_ids
    assert revise_call["previous"]["task_id"] == task_id


def test_legacy_generator_gets_instruction_as_feedback(srt) -> None:
    """没有 instruction 形参的生成器不报 TypeError；指令退回「补充要求」旧口径。"""
    generator = LegacyGenerator()
    client = new_client(srt, generator)
    task = create_s2(client)
    resp = client.post(
        f"/v1/scenarios/tasks/{task['task_id']}/messages",
        json={"instruction": "把第三段改成三点式"},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 200, resp.text
    feedback = generator.feedback_seen[-1] or ""
    assert "补充要求：把第三段改成三点式" in feedback


def test_revise_endpoint_without_instruction_is_unchanged(srt) -> None:
    """旧 `/revise`（不带 instruction）行为不变：feedback 里没有「补充要求」。"""
    generator = LegacyGenerator()
    client = new_client(srt, generator)
    task = create_s2(client, submit=True)
    task_id = task["task_id"]
    review_id = client.get(
        f"/v1/scenarios/tasks/{task_id}", headers=bearer("clerk-key")
    ).json()["pending_review"]["id"]
    client.post(
        f"/v1/scenarios/reviews/{review_id}/decide",
        json={"decision": "reject", "reason_code": "要素缺失", "reason_text": "缺联系方式"},
        headers=bearer("reviewer-key"),
    )
    resp = client.post(
        f"/v1/scenarios/tasks/{task_id}/revise",
        json={"mode": "regenerate"},
        headers=bearer("clerk-key"),
    )
    assert resp.status_code == 200, resp.text
    feedback = generator.feedback_seen[-1] or ""
    assert "补充要求" not in feedback
    assert "审核意见" in feedback


# ---------------------------------------------------------------------------
# 4) 会话证据：事件流 / 本轮指令 / 材料 / 失败可见
# ---------------------------------------------------------------------------
def write_session(
    run_root: Path,
    label: str,
    *,
    task_id: str,
    session_id: str,
    stage: str = "revise",
    exit_code: int = 0,
    started_at: str = "2026-12-01T18:05:00+08:00",
    instruction: str | None = None,
    material_doc_ids: list[str] | None = None,
    events: list[dict] | None = None,
    stderr: str = "",
) -> Path:
    base = run_root / "dsh" / label
    base.mkdir(parents=True, exist_ok=True)
    events_path = base / "events.jsonl"
    events_path.write_text(
        "".join(json.dumps(item, ensure_ascii=False) + "\n" for item in (events or [])),
        encoding="utf-8",
    )
    stderr_path = base / "stderr.log"
    stderr_path.write_text(stderr, encoding="utf-8")
    prompt_path = base / "prompt.txt"
    prompt_path.write_text("prompt", encoding="utf-8")
    meta = {
        "task_id": label,
        "business_task_id": task_id,
        "stage": stage,
        "scenario": "S2",
        "profile": "biz",
        "started_at": started_at,
        "elapsed_s": 18.5,
        "exit_code": exit_code,
        "timed_out": False,
        "launch_error": None,
        "session_id": session_id,
        "events": len(events or []),
        "tool_calls": 3,
        "target_revision": 2,
        "write_tools": ["mcp__business__biz_revision_revise"],
        "events_path": str(events_path),
        "prompt_path": str(prompt_path),
        "stderr_path": str(stderr_path),
    }
    if instruction:
        meta["instruction"] = instruction
    if material_doc_ids:
        meta["material_doc_ids"] = material_doc_ids
    (base / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return base


def test_task_sessions_expose_instruction_events_and_files(srt, tmp_path) -> None:
    client = new_client(srt, dsh_root=tmp_path / "run")
    task = create_s2(client)
    task_id = task["task_id"]
    write_session(
        tmp_path / "run",
        "S2-revise-01",
        task_id=task_id,
        session_id="session-b3-0001",
        instruction="把第三段改成三点式",
        material_doc_ids=["mat-001"],
        events=[
            {"type": "session", "sessionId": "session-b3-0001"},
            {
                "type": "tool_call",
                "callId": "call-1",
                "tool": "mcp__business__biz_read_context",
                "input": {"task_id": task_id},
            },
            {
                "type": "tool_result",
                "callId": "call-1",
                "status": "completed",
                "result": {"ok": True},
            },
            {"type": "text", "text": "DONE"},
        ],
    )
    body = client.get(
        f"/v1/scenarios/tasks/{task_id}/sessions", headers=bearer("clerk-key")
    ).json()
    assert body["total"] == 1
    item = body["items"][0]
    assert item["session_id"] == "session-b3-0001"
    assert item["instruction"] == "把第三段改成三点式"
    assert item["material_doc_ids"] == ["mat-001"]
    assert item["target_revision"] == 2
    types = [event["type"] for event in item["event_items"]]
    assert types == ["session", "tool_call", "tool_result", "text"]
    tool_call = item["event_items"][1]
    assert tool_call["tool"] == "mcp__business__biz_read_context"
    assert task_id in tool_call["text"]
    assert item["event_items_truncated"] is False
    files = {row["name"] for row in item["evidence_files"]}
    assert {"meta.json", "events.jsonl", "stderr.log", "prompt.txt"} <= files
    assert item["stderr_tail"] is None
    # 任务详情也带同样的会话绑定（面板首屏用）
    detail = client.get(f"/v1/scenarios/tasks/{task_id}", headers=bearer("clerk-key")).json()
    assert detail["sessions"][0]["instruction"] == "把第三段改成三点式"
    assert detail["generation_status"] == "committed"


def test_failed_session_exposes_stderr_and_truncation(srt, tmp_path) -> None:
    client = new_client(srt, dsh_root=tmp_path / "run")
    task = create_s2(client)
    task_id = task["task_id"]
    events = [{"type": "tool_call", "callId": f"c{index}", "tool": "t", "input": {}} for index in range(260)]
    write_session(
        tmp_path / "run",
        "S2-revise-02",
        task_id=task_id,
        session_id="session-b3-0002",
        exit_code=1,
        events=events,
        stderr="MALFORMED_RESPONSE: tool args are not valid JSON",
    )
    item = client.get(
        f"/v1/scenarios/tasks/{task_id}/sessions", headers=bearer("clerk-key")
    ).json()["items"][0]
    assert item["exit_code"] == 1
    assert "MALFORMED_RESPONSE" in (item["stderr_tail"] or "")
    assert len(item["event_items"]) == 200
    assert item["event_items_truncated"] is True


def test_sessions_survive_broken_events_file(srt, tmp_path) -> None:
    client = new_client(srt, dsh_root=tmp_path / "run")
    task = create_s2(client)
    task_id = task["task_id"]
    base = write_session(
        tmp_path / "run",
        "S2-revise-03",
        task_id=task_id,
        session_id="session-b3-0003",
        events=[{"type": "text", "text": "ok"}],
    )
    (base / "events.jsonl").write_text("{not json\n", encoding="utf-8")
    resp = client.get(
        f"/v1/scenarios/tasks/{task_id}/sessions", headers=bearer("clerk-key")
    )
    assert resp.status_code == 200
    item = resp.json()["items"][0]
    assert item["event_items"] == []
    assert item["event_items_truncated"] is False


def test_sessions_of_other_task_are_not_exposed(srt, tmp_path) -> None:
    client = new_client(srt, dsh_root=tmp_path / "run")
    task = create_s2(client)
    other = create_s2(client, idem="b3-s2-other")
    write_session(
        tmp_path / "run",
        "S2-initial-09",
        task_id=other["task_id"],
        session_id="session-b3-0009",
        stage="initial",
    )
    body = client.get(
        f"/v1/scenarios/tasks/{task['task_id']}/sessions", headers=bearer("clerk-key")
    ).json()
    assert body["items"] == []
    assert body["generation_status"] == "unknown"
