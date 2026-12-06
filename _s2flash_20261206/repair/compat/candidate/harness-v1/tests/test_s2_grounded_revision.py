"""S2 grounding, actual submission paths and scoped DSH write receipts."""
from unittest.mock import patch

from pathlib import Path

import pytest

from gov_harness.models import content_digest
from scenarios.s2_grounding import basis_evidence, grounding_issues
from test_notice_first_draft import notice, validate
from test_business_mcp import brt, bclient, server, bearer, open_task
from test_dsh_generator import FakeDSH, build_client, make_generator, _clerk_subject
from scenarios import dsh_generator as generators


@pytest.mark.parametrize("doc_type", ["通知","请示","报告"])
def test_distinct_citations_and_raw_preservation(doc_type):
    data = notice()
    data["doc_type"] = doc_type
    raw = "材料已整理。请核阅。"
    result = validate(data, raw)
    assert result["validation"]["ok"]
    assert result["model_raw"] == raw
    assert [e["kind"] for e in result["basis_evidence"]] == ["source_title","source_article"]
    assert validate(data,result["draft_md"])["draft_md"] == result["draft_md"]
    separate = result["draft_md"].replace("《资料清单》、《整理指南》第二条", "《资料清单》，并按《整理指南》第二条")
    assert validate(data, separate, False)["validation"]["ok"]


def test_same_source_or_explicit_reference_only():
    def evidence(text, title="交办单"):
        return basis_evidence("《办法》第三条", [{"doc_id":"a","title":title,"text":text}])
    assert evidence("请根据《办法》第三条规定办理。")["kind"] == "explicit_reference"
    assert evidence("该文第三条规定办理。另附《办法》。")["status"] == "missing"
    assert evidence("本文仅供体例参考。根据《办法》第三条规定办理。")["status"] == "style_only"
    assert evidence("第三条 工作规范。附件样表仅供体例参考。","办法")["kind"] == "source_article"
    assert evidence("第三条 本文旧例。\n本办法已废止。","办法")["status"] == "revoked"
    assert evidence("第三条 工作规范。旧版《办法》已废止。","办法")["kind"] == "source_article"


@pytest.mark.parametrize("required,expected", [(True,False),(False,True)])
def test_basis_optional_or_missing(required,expected):
    data = notice()
    data["elements"].update(basis=[], basis_required=required)
    data["references"] = []
    result = validate(data,"已完成现有资料整理。")
    assert result["validation"]["ok"] == expected
    if required:
        assert "依据待补" in result["validation"]["issues"][0]["message"]
        assert result["basis_evidence"][0]["status"] == "missing"
    assert not validate(data,"依据待补。")["validation"]["ok"]


def test_same_actor_and_action_and_historical_context():
    data = notice()
    data["references"][0]["text"] = "请甲管理组负责巡查，乙管理组负责整理。"
    for body, ok in [("请甲管理组负责巡查。",True), ("请乙管理组负责巡查。",False),
                     ("无需开展巡查。",True), ("此前已经开展巡查。",True),
                     ("拟请批准开展巡查。",True)]:
        assert (not grounding_issues(body,data)) == ok, body
    data["references"][0]["text"] += "本次不安排巡查。"
    assert "矛盾" in str(grounding_issues("请甲管理组负责巡查。",data))


def test_both_routes_block_and_allow_edit(bclient,server):
    data = notice()
    data["doc_type"] = "请示"
    data["elements"]["basis"] = ["《补充办法》第三条"]
    task = open_task(bclient,input_data=data)
    base = f"/v1/scenarios/tasks/{task}"
    headers = bearer("clerk-key")
    first = server.biz_draft_write(task_id=task, content="现请核阅。")
    assert first["ok"] and not first["validation"]["ok"]
    assert "依据待补" in str(first["validation"])
    assert bclient.post(base+"/submit",headers=headers).status_code == 409
    assert server.biz_draft_submit(task_id=task,revision=1)["error"]["status"] == 409
    assert bclient.get(base,headers=headers).json()["pending_review"] is None
    added = bclient.post(base+"/materials",json={"name":"补充办法.txt","text":"第三条 有关文件应归档。"},headers=headers)
    assert added.status_code == 200, added.text
    text = first["content"].replace("现请核阅。","根据《补充办法》第三条，现请核阅。")
    manual = bclient.post(base+"/revise",json={"mode":"manual","content":text,"expected_revision":1},headers=headers)
    assert manual.status_code == 200, manual.text
    assert manual.json()["validation"]["ok"]
    assert server.biz_draft_submit(task_id=task,revision=1)["error"]["status"] == 409
    assert bclient.post(base+"/submit",json={"expected_revision":2},headers=headers).status_code == 200
    assert bclient.get(base+"/revisions/1",headers=headers).json()["validation"]["ok"] is False


def test_machine_write_rejects_material_or_manual_race(bclient, server):
    data = notice()
    data["references"] = data["references"][:1]
    task = open_task(bclient,input_data=data)
    first = server.biz_draft_write(task_id=task,content="请整理资料。")
    assert first["ok"]
    base = f"/v1/scenarios/tasks/{task}"
    headers = bearer("clerk-key")
    guard = dict(revision=2,expected_parent=1,expected_input_digest=content_digest(data),
                 source="revised",content="修订后的内容。")
    assert bclient.post(base+"/materials",json={"name":"补充材料.txt","text":"请整理材料。"},headers=headers).status_code == 200
    assert bclient.post(base+"/drafts",json=guard,headers=headers).status_code == 409
    data = bclient.get(base,headers=headers).json()["input"]
    guard["expected_input_digest"] = content_digest(data)
    manual = bclient.post(base+"/revise",json={"mode":"manual","content":"人工稿","expected_revision":1},headers=headers)
    assert manual.status_code == 200
    assert bclient.post(base+"/drafts",json=guard,headers=headers).status_code == 409
    assert bclient.get(base,headers=headers).json()["head"]["content"] == "人工稿"


def test_default_create_runs_one_targeted_session(tmp_path, monkeypatch, server):
    profile = Path(__file__).resolve().parents[1] / "dsh/profile/cordis.patch.yml"
    assert "DSH_S2_WRITE_SCOPE: !!js process.env.DSH_S2_WRITE_SCOPE" in profile.read_text("utf8")
    runtime, client = build_client(tmp_path)
    data = notice()
    original = "请开展巡查。"
    repaired = "请整理现有资料。"
    class ScopedRunner(FakeDSH):
        def __call__(self, command, *, cwd, env, prompt_bytes, timeout_s):
            with patch.dict("os.environ", {"DSH_S2_WRITE_SCOPE":env.get("DSH_S2_WRITE_SCOPE","")}):
                return super().__call__(command,cwd=cwd,env=env,prompt_bytes=prompt_bytes,timeout_s=timeout_s)
        def _act(self, contract):
            self.server.set_http_client(self.client)
            task = contract["task_id"]
            if contract["stage"] == "initial":
                answer = self.server.biz_draft_write(task_id=task,content=original)
            else:
                answer = self.server.biz_revision_revise(task_id=task,content=repaired)
                assert self.server.biz_revision_revise(task_id=task,content=repaired,new_revision=3)["error"]["status"] == 409
                again = self.server.biz_revision_revise(task_id=task,content=repaired)
                assert again["ok"] and again["revision"] == 2
                rejected = self.server.biz_revision_revise(task_id=task,content="不同修订")
                assert rejected["error"]["status"] == 409
            assert answer["ok"], answer
            return answer
    runner = ScopedRunner(server, client)
    monkeypatch.setattr(generators.run_task, "_execute", runner)
    generator = make_generator(client,tmp_path,runner)
    service = client.app.state.gov.scenarios.service()
    service._generator = generator
    try:
        actor = _clerk_subject()
        result = service.create(scenario_key="S2",input_data=data,actor=actor)
        assert [c["stage"] for c in runner.calls] == ["initial","revise"]
        assert result["targeted_revision"]["revision"] == 2 and result["validation"]["ok"]
        task = result["task_id"]
        one = service.review.get_revision(task,1,actor)
        two = service.review.get_revision(task,2,actor)
        assert one["output"]["model_raw"] == original and two["output"]["model_raw"] == repaired
        assert two["parent_revision"] == 1 and one["dsh_session_id"] != two["dsh_session_id"]
        assert one["artifact_digest"] != two["artifact_digest"]
        assert not service._api.claim_s2_repair(task,one["content_digest"])
        assert "巡查" in runner.prompts[1] and "依据待补" in runner.prompts[1]
    finally:
        runtime.close()
