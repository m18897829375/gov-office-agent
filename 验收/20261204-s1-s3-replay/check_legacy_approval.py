"""把旧稿原文及其原有绿色校验复制到独立ASGI实例，测试现行批准门禁。"""
import json
import sys
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parents[1] / "harness-v1"
sys.path[:0] = [str(HARNESS), str(HARNESS / "src"), str(HARNESS / "tests")]
from gov_harness.cli import build_runtime
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.generator import FixtureGenerator
from scenarios.validators import policy_claim_issues
from test_api_scenarios import bearer, create, detail, make_scenario_client, submit

old = json.loads((HERE / "public-answer-verified.json").read_text(encoding="utf-8"))
head = old["view"]["head"]


class ArchivedDraft(FixtureGenerator):
    def generate(self, **kwargs):
        result = super().generate(**kwargs)
        return replace(result, content=head["content"], output=head["output"], validation=head["validation"])


with TemporaryDirectory() as td:
    rt = build_runtime(Path(td), policy_path=SCENARIO_POLICY)
    client = make_scenario_client(rt, generator=ArchivedDraft())
    try:
        task = create(client, "S1", old["input"]).json()["task_id"]
        review = submit(client, task)
        result = client.post(f"/v1/scenarios/reviews/{review['review_id']}/decide",
                             json={"decision": "approve"}, headers=bearer("reviewer-key"))
        evidence = {
            "mode": "offline archived product draft; isolated test reviewer; no real approval",
            "source_session": old["sessions"]["session"]["session_id"],
            "old_citation_ok": head["output"]["citation_check"]["ok"],
            "old_validation_ok": head["validation"]["ok"],
            "current_http": result.status_code, "current_response": result.json(),
            "after_state": detail(client, task)["state"],
            "issues": policy_claim_issues(head["content"], head["output"]["citations"]),
        }
        assert result.status_code == 409 and evidence["after_state"] == "pending_review"
        print(json.dumps(evidence, ensure_ascii=False, indent=2))
    finally:
        client.close()
        rt.close()
