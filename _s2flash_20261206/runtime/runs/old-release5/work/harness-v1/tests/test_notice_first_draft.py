"""Notice basis and task-grounding regressions exercised at assembly and validation."""
from scenarios.validators import validate_s2
from scenarios.contracts import validate_output


def notice():
    return {
        "doc_type": "通知",
        "elements": {"issuing_agency": "测试县文化局", "main_recipient": "各服务站",
                     "subject": "开展资料整理", "basis": ["资料清单", "《整理指南》第二条"],
                     "contact": {"name": "联络岗", "phone": "1234"}},
        "references": [{"doc_id": "a", "title": "资料清单", "text": "请整理现有资料。无需报送，不设考核。"},
                       {"doc_id": "b", "title": "《整理指南》（节选）", "text": "第二条 对资料分类整理。"}],
    }


def validate(task, body, assemble=True):
    result = validate_s2(task, body, assemble=assemble, date_cn="二〇二六年十二月四日",
                         model_raw=body, request_id="regression")
    validate_output("S2", result)
    return result


def test_multiple_notice_bases_checked_separately_and_reassembly_is_idempotent():
    task = notice()
    raw = "一、认真落实《整理指南》第二条。"
    result = validate(task, raw)
    draft = result["draft_md"]
    assert result["validation"]["ok"] and draft.count("《资料清单》") == 1
    assert draft.count("《整理指南》第二条") == 1 and result["model_raw"] == raw
    assert validate(task, draft)["draft_md"] == draft
    assert validate(task, draft, False)["validation"]["ok"]
    assert all(row["in_text"] for row in result["elements_table"] if row["name"] == "basis")


def test_unknown_document_conflict_and_article_from_different_reference_stay_in_draft():
    task = notice()
    task["references"][0]["text"] += "第三条 原分类口径。"
    task["references"][1]["text"] += "《资料清单》已废止。"
    task["elements"]["basis"] += ["《整理指南》第三条", "其他文件"]
    result = validate(task, "请整理资料。")
    assert not result["validation"]["ok"]
    assert "资料清单" not in result["draft_md"]
    assert "第三条" not in result["draft_md"] and "其他文件" not in result["draft_md"]
    assert sum(i["code"] == "citation_doc_unknown" for i in result["validation"]["issues"]) == 3


def test_notice_excludes_background_dates_and_negated_duties():
    task = notice()
    task["references"][0]["text"] += "材料发布日期为2026年10月12日。"
    draft = "请于2026年10月12日前报送材料。请在三个工作日内完成筛选。请将结果纳入考核。"
    result = validate(task, draft)
    assert {i["field"] for i in result["validation"]["issues"]} == {"报送", "考核", "deadline"}
    assert sum(i["field"] == "deadline" for i in result["validation"]["issues"]) == 2
    assert validate(task, "无需报送，不设考核。")["validation"]["ok"]
    task["references"][0]["text"] = "须于2026年10月12日前报送材料。请在三个工作日内完成筛选。请将结果纳入考核。"
    assert validate(task, draft)["validation"]["ok"]


def test_report_uses_its_own_lead_for_verified_bases():
    task = notice()
    task["doc_type"] = "报告"
    result = validate(task, "请核阅。")
    assert "根据《资料清单》、《整理指南》第二条，现将有关情况报告如下。" in result["draft_md"]
    assert "现将有关事项通知如下" not in result["draft_md"]

def test_extra_operative_citation_requires_source_and_article():
    task = notice()
    for extra in ["根据《补充办法》", "依据《整理指南》第五条", "按照《资料清单》、《补充办法》"]:
        result = validate(task, extra + "，请整理资料。")
        assert any(i["code"] == "citation_doc_unknown" for i in result["validation"]["issues"])
    assert validate(task, "可阅读《阅读手册》。")["validation"]["ok"]


def test_duty_label_or_negation_with_recipient_cannot_support_assignment():
    task = notice()
    for material in ["情况报送制度介绍。", "无需另行向办公室报送。", "年度考核制度介绍。"]:
        task["references"][0]["text"] = material
        body = "请向办公室报送统计材料。" if "报送" in material else "请将办理结果纳入考核。"
        assert not validate(task, body)["validation"]["ok"]
    task["references"][0]["text"] = "请各服务站向办公室报送统计材料。"
    assert validate(task, "请向办公室报送统计材料。")["validation"]["ok"]


def training_task(source=""):
    task = notice()
    task["references"][0]["text"] = "根据《资料清单》要求，请于2026年12月8日前在服务站展示查询指引。" + source
    return task


def test_extra_training_clause_removed_without_removing_other_work():
    task = training_task()
    body = "三、请各服务站结合实际，加强工作人员培训，确保准确提供查询指引。"
    result = validate(task, body)
    assert result["validation"]["ok"]
    assert "三、请各服务站结合实际，确保准确提供查询指引。" in result["draft_md"]
    assert "培训" not in result["draft_md"] and result["model_raw"] == body
    assert validate(task, result["draft_md"], False)["validation"]["ok"]


def test_standalone_training_replaced_by_one_verbatim_source_action_only():
    for evidence in ["无需组织工作人员培训。", "旧版培训材料已归档。", "去年已开展工作人员培训。"]:
        task = training_task(evidence)
        result = validate(task, "二、开展工作人员培训。")
        assert "二、请于2026年12月8日前在服务站展示查询指引。" in result["draft_md"]
        assert "培训" not in result["draft_md"] and result["validation"]["ok"]


def test_explicit_training_is_preserved_and_descriptions_are_not_training_orders():
    for body, source in [
        ("二、加强工作人员培训。", "请各服务站加强工作人员培训。"),
        ("请归档培训材料。", ""), ("无需组织工作人员培训。", ""), ("此前已开展业务培训。", ""),
    ]:
        result = validate(training_task(source), body)
        assert body in result["draft_md"] and result["validation"]["ok"]


def test_mixed_or_ambiguous_training_retains_original_and_blocks_review():
    for source, body in [
        ("", "二、请整理档案并组织工作人员培训。"),
        ("", "如有需要，组织工作人员培训。"),
        ("请组织工作人员培训。无需组织工作人员培训。", "请组织工作人员培训。"),
        ("请核对现有资料。", "请开展培训。"),
        ("如有需要，请组织工作人员培训。", "请组织工作人员培训。"),
        ("表述示例：请开展培训。", "请开展培训。"),
    ]:
        result = validate(training_task(source), body)
        assert body in result["draft_md"] and not result["validation"]["ok"]
        assert any(i["field"]=="training" and "培训" in i["message"] for i in result["validation"]["issues"])
    result = validate(training_task(), "请开展工作人员培训。", False)
    assert result["draft_md"] == "请开展工作人员培训。" and not result["validation"]["ok"]


def test_coordinated_training_preserves_sentence_for_review_or_accepts_its_source():
    body = "请在本月完成归档清点和工作人员培训工作。"
    for mode in [True, False]:
        for source in ["", "人员培训资料已经归档。", "无需组织人员培训。", "曾经组织工作人员培训。"]:
            result = validate(training_task(source), body, mode)
            assert body in result["draft_md"]
            assert any(i["field"] == "training" and "归档清点和工作人员培训工作" in i["message"]
                       for i in result["validation"]["issues"])
        result = validate(training_task(body), body, mode)
        assert body in result["draft_md"] and not any(i["field"] == "training" for i in result["validation"]["issues"])

    for given in ["此前已完成归档清点和人员培训工作。", "无需完成归档清点和人员培训工作。",
                  "请完成归档清点和人员培训材料整理。", "请完成归档清点和人员培训工作台账核对。",
                  "请完成归档清点和《人员培训手册》校对。"]:
        result = validate(training_task(), given)
        assert given in result["draft_md"] and result["validation"]["ok"]
