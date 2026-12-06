"""C5 验收：Validators + RealGenerator(MockEngine) + mock e2e 证据。"""

from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from gov_harness.models import FakeClock

from scenarios.contracts import validate_output
from scenarios.engine import MockEngine
from scenarios.prompting import MAX_TOKENS, render_prompt
from scenarios.real_generator import RealGenerator, to_chinese_date
from scenarios.validators import (
    check_citations,
    format_structure,
    validate_s1,
    validate_s2,
    validate_s3,
)
from scenarios.e2e import run_e2e

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "scenarios" / "e2e" / "fixtures"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make_generator(tmp_path: Path) -> RealGenerator:
    engine = MockEngine(requests_path=tmp_path / "requests.jsonl")
    return RealGenerator(
        engine=engine,
        clock=FakeClock(datetime(2026, 11, 27, 9, 0, 0)),
    )


def test_s2_rejects_unprovided_explicit_deadline_but_accepts_equivalent_dates():
    data = load("s2_demo.json")["input"]
    data["elements"]["deadline"] = "2026-12-15"
    body = "请于2026年12月10日前报送，寄送截止日期为二〇二六年十二月十五日。"
    result = validate_s2(data, body, assemble=True, date_cn="二〇二六年十二月四日",
                         model_raw=body, request_id="unprovided-date")
    issues = [i["message"] for i in result["validation"]["issues"] if i["code"] == "other"]
    assert len(issues) == 1 and "2026年12月10日" in issues[0]
    assert not result["validation"]["ok"]


def test_s2_title_accepts_subject_containing_explanation_but_rejects_metadata():
    def title_ok(line):
        return format_structure(line + "\n各服务点：\n正文\n演练县文化局\n二〇二六年十二月四日")["detail"]["title"]

    assert title_ok("演练县文化局关于活动行前说明的通知")
    assert title_ok("演练县文化局关于梳理收费依据的通知")
    assert not title_ok("说明：以下是活动通知")
    assert not title_ok("依据：《活动指南》的通知")


def test_mock_generator_outputs_match_contracts(tmp_path) -> None:
    generator = make_generator(tmp_path)
    for key, name in (("S1", "s1_demo.json"), ("S3", "s3_demo.json")):
        fixture = load(name)
        result = generator.generate(
            scenario_key=key,
            input_data=fixture["input"],
            stage="initial",
            assemble=True,
        )
        assert result.mock is True
        assert result.model == "mock"
        assert result.validation["ok"] is True, result.validation
        validate_output(key, result.output)

    s2 = load("s2_demo.json")
    raw = generator.generate(
        scenario_key="S2", input_data=s2["input"], stage="initial", assemble=False
    )
    assert raw.validation["ok"] is False
    assert any(
        issue["code"] == "missing_contact_block" for issue in raw.validation["issues"]
    )
    assert raw.output["assembly"]["assembled"] is False
    validate_output("S2", raw.output)

    assembled = generator.generate(
        scenario_key="S2", input_data=s2["input"], stage="revise", assemble=True
    )
    assert assembled.validation["ok"] is True
    assert assembled.output["format_check"]["ok"] is True
    assert "联系人：" in assembled.content
    validate_output("S2", assembled.output)

    records = [
        json.loads(line)
        for line in (tmp_path / "requests.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(records) == 4
    assert all(record["mock"] is True for record in records)
    assert all(record["engine"] == "mock" for record in records)


def test_s1_citation_exactness_and_s2_assembly() -> None:
    s1 = load("s1_demo.json")
    documents = s1["input"]["documents"]
    good_quote = "项目完成后连续两年未使用的结余资金，由县财政局按百分之百收回统筹使用。"
    good = check_citations(
        documents,
        [{"doc_id": "doc-pq-001", "article": "第八条", "quote": good_quote}],
    )
    assert good["ok"] is True

    bad = check_citations(
        documents,
        [
            {
                "doc_id": "doc-pq-001",
                "article": "第八条",
                "quote": "项目完成后连续三年未使用的结余资金",
            }
        ],
    )
    assert bad["ok"] is False
    assert bad["reason"] == "quote_not_verbatim"

    unknown = check_citations(
        documents,
        [{"doc_id": "doc-x", "article": "第八条", "quote": good_quote}],
    )
    assert unknown["ok"] is False
    assert unknown["per_citation"][0]["article_found"] is False

    parsed_good = {
        "refused": False,
        "answer": "会收回。",
        "citations": [
            {"doc_id": "doc-pq-001", "article": "第八条", "quote": good_quote}
        ],
        "refusal_reason": None,
    }
    out = validate_s1(
        s1["input"], parsed_good, model_raw=json.dumps(parsed_good, ensure_ascii=False), request_id="r1"
    )
    assert out["validation"]["ok"] is True
    assert out["citation_check"]["ok"] is True

    parsed_bad = dict(parsed_good)
    parsed_bad["citations"] = [
        {"doc_id": "doc-pq-001", "article": "第八条", "quote": "编造的引用"}
    ]
    bad_out = validate_s1(
        s1["input"], parsed_bad, model_raw=json.dumps(parsed_bad, ensure_ascii=False), request_id="r2"
    )
    assert bad_out["validation"]["ok"] is False
    assert any(
        issue["code"] == "citation_not_verbatim"
        for issue in bad_out["validation"]["issues"]
    )

    s2 = load("s2_demo.json")
    raw = validate_s2(
        s2["input"],
        s2["mock"]["body"],
        assemble=False,
        date_cn="二〇二六年十一月二十七日",
        model_raw=s2["mock"]["body"],
        request_id="r3",
    )
    assert raw["validation"]["ok"] is False
    assert any(
        issue["code"] == "missing_contact_block" for issue in raw["validation"]["issues"]
    )
    full = validate_s2(
        s2["input"],
        s2["mock"]["body"],
        assemble=True,
        date_cn="二〇二六年十一月二十七日",
        model_raw=s2["mock"]["body"],
        request_id="r4",
    )
    assert full["validation"]["ok"] is True
    assert full["format_check"]["ok"] is True
    assert "联系人：王××" in full["draft_md"]
    assert to_chinese_date(date(2026, 11, 27)) == "二〇二六年十一月二十七日"


def test_s3_normalizes_strings_and_flags_owner_deadline() -> None:
    s3 = load("s3_demo.json")
    attendees = [item["name"] for item in s3["input"]["attendees"]]
    parsed = {
        "topics": ["2026年重点项目推进工作"],
        "decisions": ["由王××牵头形成项目清单"],
        "action_items": [
            {"task": "完成清单", "owner": "王××", "deadline": "2026-12-10"}
        ],
        "attendees": attendees,
    }
    out = validate_s3(
        s3["input"],
        parsed,
        model_raw=json.dumps(parsed, ensure_ascii=False),
        request_id="r5",
    )
    assert out["validation"]["ok"] is True
    assert out["topics"] == [{"text": "2026年重点项目推进工作"}]
    assert "2026年重点项目推进工作" in out["minutes_md"]
    validate_output("S3", out)

    bad = {
        "topics": ["议题"],
        "decisions": ["决议"],
        "action_items": [
            {"task": "完成清单", "owner": "名单外的人", "deadline": "下个月"}
        ],
        "attendees": attendees,
    }
    bad_out = validate_s3(
        s3["input"],
        bad,
        model_raw=json.dumps(bad, ensure_ascii=False),
        request_id="r6",
    )
    assert bad_out["validation"]["ok"] is False
    assert bad_out["consistency"]["ok"] is False
    codes = {item["code"] for item in bad_out["validation"]["issues"]}
    assert "owner_not_attendee" in codes
    assert "deadline_unparsable" in codes


def test_s1_article_and_answer_quantity_are_checked_separately():
    docs = [{"doc_id": "d", "text": "第一条 登记期限为5个工作日。\n第二条 审核期限为12个工作日。"}]
    citation = {"doc_id": "d", "article": "第一条", "quote": "审核期限为12个工作日。"}
    assert not check_citations(docs, [citation])["ok"]
    citation["article"] = "第二条"
    for answer, expected in [("审核期限为十二个工作日。", True), ("审核期限为5个工作日。", False)]:
        result = validate_s1({"documents": docs}, {"answer": answer, "citations": [citation]},
                             model_raw=answer, request_id="check")
        assert result["citation_check"]["ok"]
        assert result["validation"]["ok"] == expected


def test_s1_single_claim_and_refusal_cannot_carry_unverified_facts():
    data = {"question": "可以延期吗？", "documents": [
        {"doc_id": "d", "text": "第一条 不得延期办理。"}]}
    citation = {"doc_id": "d", "article": "第一条", "quote": "不得延期办理。"}
    for statement in ("延期办理。", "可以延期办理。", "需要报批。"):
        draft = validate_s1(data, {"answer": statement, "citations": [citation]}, model_raw="", request_id="a")
        assert not draft["validation"]["ok"]
    refused = validate_s1(data, {"refused": True, "answer": "材料未说明，罚款500元。"},
                          model_raw="", request_id="b")
    assert not refused["validation"]["ok"]
    assert "500" not in refused["answer_md"]


def test_s3_no_decision_pending_deadline_and_calendar_date():
    data = {"attendees": [{"name": "甲"}]}
    for deadline, expected in [("待定", True), ("2024-02-29", True), ("2026-02-29", False)]:
        result = validate_s3(data, {"attendees": ["甲"], "decisions": [],
                             "action_items": [{"owner": "甲", "task": "核对记录", "deadline": deadline}]},
                             model_raw="", request_id="check")
        assert result["validation"]["ok"] == expected


def test_s3c_0016_next_meeting_dates_are_not_action_deadlines():
    data = {"meeting_time": "2026-04-03", "attendees": [{"name": "甲"}],
            "transcript": "会议同意该报告，要求区政府将民生实事候选项目按照区十七届人大六次会议安排，提请代表审议。"
                          "会议表决通过了《广州市越秀区人大常委会关于召开越秀区第十七届人民代表大会第六次会议的决定》，"
                          "决定于2026年4月13日至14日召开区十七届人大六次会议，会期2天。"}
    for day, expected in [("2026-04-13", False), ("2026-04-30", False), ("待定", True)]:
        action = {"owner": "待确认", "task": "区政府提请代表审议", "deadline": day}
        result = validate_s3(data, {"attendees": ["甲"], "action_items": [action]},
                             model_raw="", request_id="s3c-0016")
        violations = [v["code"] for v in result["consistency"]["violations"]]
        assert ("deadline_not_supported" not in violations) == expected
        assert "owner_not_attendee" in violations


def test_prompt_render_includes_input_feedback_and_fingerprint() -> None:
    s1 = load("s1_demo.json")
    rendered = render_prompt(
        "S1",
        s1["input"],
        feedback="引用未逐字命中",
        previous={"content": "上一版", "validation": {"ok": False, "issues": []}},
    )
    assert s1["input"]["question"] in rendered.text
    assert "引用未逐字命中" in rendered.text
    assert "上一版" in rendered.text
    assert rendered.fingerprint.startswith("sha256:")
    assert rendered.version == "S1-policy-qa.v0"

    s2 = load("s2_demo.json")
    body_prompt = render_prompt("S2", s2["input"])
    assert "只写正文" in body_prompt.text
    assert body_prompt.version == "S2-doc-draft.body.v0"
    assert MAX_TOKENS["S1"] == 1024
    assert MAX_TOKENS["S3"] == 3072


def test_mock_e2e_passes_and_writes_evidence(tmp_path, capsys) -> None:
    out = tmp_path / "e2e"
    code = run_e2e.main(
        ["--engine", "mock", "--out", str(out), "--run-id", "test-mock"]
    )
    assert code == 0
    # WP13-B1：mock 只作 CI/断网口径，必须显式提示，并写进 summary 的引擎角色。
    assert "仅用于 CI" in capsys.readouterr().err
    run_dir = out / "test-mock"
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["engine"] == "mock"
    assert summary["engine_role"] == "ci"
    assert summary["mock"] is True
    assert summary["result"] == "pass"
    assert len(summary["assertions"]) == 5
    assert all(item["ok"] for item in summary["assertions"])
    assert summary["review_chain_ok"] is True
    assert summary["tasks"]["S2"]["final_revision"] == 2
    assert summary["tasks"]["S2-restore"]["final_revision"] == 3
    # 2026-11-30（P1-01 收口，归因 P1-02）：gateway.py 增加身份注入审计字段
    # （decision.made / deny 的 tenant_id、args_digest、subject），src 边界快照随之变化。
    # 仅更新快照常量：old=sha256:7358865b -> new=sha256:b0972850；行为断言未改。
    assert summary["boundary"]["src"]["digest"].startswith("sha256:b0972850")
    # E193：e2e 不再自算评测分数（评分交给 s3-eval）；保留等价的结构断言：
    # S2 装配稿必须通过输出契约的结构门禁（`contracts/S2.schema.json#/$defs/FormatDetail`）。
    assert "scores" not in summary
    s2_format = summary["tasks"]["S2"].get("format_check") or {}
    assert s2_format.get("ok") is True
    assert s2_format.get("detail") == {
        "title": True,
        "receiver": True,
        "date": True,
        "sign": True,
    }

    for name in ("requests.jsonl", "events.ndjson", "audit.ndjson", "trajectory.ndjson"):
        path = run_dir / name
        assert path.is_file()
        assert path.stat().st_size > 0
    finals = list((run_dir / "final").glob("*.md"))
    assert len(finals) == 4
    assert any("S1" in path.name for path in finals)
