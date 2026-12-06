"""Compatibility probes for evidence-backed reporting and completed dispositions."""
import pytest
from test_notice_first_draft import notice, training_task, validate

SOURCE = "请各服务站向办公室报送统计材料。"
DRAFT = "请向办公室报送统计材料。"


@pytest.mark.parametrize("source,draft,passes", [
    (SOURCE, DRAFT, True),
    (SOURCE, "请向宣传科报送统计材料。", False),
    (SOURCE, "请向办公室报送业绩材料。", False),
    (SOURCE, "请各乡镇向办公室报送统计材料。", False),
    ("请各乡镇向办公室报送统计材料。", DRAFT, False),
    ("无需另行向办公室报送统计材料。", DRAFT, False),
    (SOURCE + "无需向办公室报送统计材料。", DRAFT, False),
    ("去年曾要求各服务站向办公室报送统计材料。", DRAFT, False),
    ("历史办理记录。" + SOURCE, DRAFT, False),
    ("仅限夜班。" + SOURCE, DRAFT, False),
    ("如需登记，请各服务站向办公室报送统计材料。", DRAFT, False),
    ("事项：开展资料整理。" + SOURCE, DRAFT, True),
    ("事项：车辆核验。" + SOURCE, DRAFT, False),
    ("事项：开展资料整理。办理事项：车辆核验。" + SOURCE, DRAFT, False),
])
def test_same_reporting_assignment_requires_an_operative_source(source, draft, passes):
    task = notice()
    task["references"][0]["text"] = source
    validation = validate(task, draft)["validation"]
    assert validation["ok"] == passes, validation


@pytest.mark.parametrize("body,requires_disposition_evidence", [
    ("此前已完成归档清点和人员培训工作。", False),
    ("此前已完成归档清点和人员培训工作，办理记录已经归档。", True),
    ("此前已经归档。", True),
    ("此前已完成归档。", True),
    ("此前已完成归档清点和复核。", True),
    ("此前已完成归档清点。材料已经归档完毕。", True),
])
def test_catalogue_inventory_is_distinct_from_completed_filing(body, requires_disposition_evidence):
    result = validate(training_task(), body)
    assert body in result["draft_md"]
    issues = result["validation"]["issues"]
    assert any(i["field"] == "事实或交办" for i in issues) == requires_disposition_evidence, issues
