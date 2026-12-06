from pathlib import Path
import hashlib,json,sys
root=Path(__file__).resolve().parent
version=sys.argv[1]
h=root/version/"harness-v1"
sys.path[:0]=[str(h),str(h/"src"),str(h/"tests")]
evidence={"version":version}
campaign=root.parent
index=json.loads((campaign/"qa/field-independent/D-handoff-false-alarms-5.json").read_bytes())
cases={x["case"]:campaign.parent/x["detail"] for x in index}
cases["field-34"]=next((campaign/"field/day-20261206-39924/live-results/main-D-5").glob("*/03-field-34/detail.json"))
replays={key:json.loads(path.read_bytes())["task"] for key,path in cases.items()}
from test_notice_first_draft import validate
from scenarios.validators import _notice_duty_issues
write_trace=next(t for t in json.loads((campaign/"qa/field-independent/day-20261206/field34-write-chain.json").read_bytes()) if t["cell"]=="main-D-5")
chain_task=write_trace["task_id"]
events=Path(write_trace["sessions"][0]["folder"])/"events.jsonl"
chain=[e for line in events.read_bytes().splitlines() if (e:=json.loads(line)).get("type")=="tool_call" and e.get("tool")=="mcp__business__biz_draft_write"]
evidence["raw_field34_events_sha256"]=hashlib.sha256(events.read_bytes()).hexdigest()
historical={}
for name, task in replays.items():
    data=task["input"]
    body=task["head"]["output"]["model_raw"]
    issues=validate(data,body)["validation"]["issues"]
    historical[name]={"source":str(cases[name]),"original_revision":task["head"]["revision"],"issues":issues}
    if version in ("D-debug","D-debug2","D-debug3","D-debug4"):
        assert all(x["field"]!="报送" for x in issues),(name,issues)
        if name=="field-34":assert any(x["field"]=="assignment" and "汇总" in x["message"] for x in issues)
evidence["historical"]=historical
if version in ("D-debug","D-debug2","D-debug3","D-debug4"):
    from copy import deepcopy
    data=replays["field-34"]["input"]
    simple="并将登记结果报送至演练资料岗。"
    for doc in ["通知","报告","请示"]:
        data={**data,"doc_type":doc}
        authorized=deepcopy(data)
        authorized["references"][0]["text"]+="。登记结果由演练资料岗统一汇总。"
        assert not _notice_duty_issues(simple+"登记结果由演练资料岗统一汇总。",authorized)
        ambiguous=deepcopy(data)
        ambiguous["elements"]["contact"]["name"]="后勤资料岗"
        ambiguous["references"][0]["text"]=ambiguous["references"][0]["text"].replace("联系人：演练资料岗","联系人：后勤资料岗")
        assert _notice_duty_issues("并将登记结果报送至后勤资料岗。",ambiguous)

        assert not _notice_duty_issues(simple,data)
        for text in ["并将登记结果报送至档案岗。","并将登记清单报送至演练资料岗。",
                     "每日将登记结果报送至演练资料岗。","请全县学校办理，并将登记结果报送至演练资料岗。",
                     "并将登记结果报送至演练资料岗。登记结果由演练资料岗统一汇总。",
                     "并将登记结果报送至演练资料岗和检查组。","请乙组办理，并将登记结果报送至演练资料岗。","并将登记结果交档案中心。"]:
            assert _notice_duty_issues(text,data),(doc,text)
        for negative in ["无需另行报送","免报","不得将登记结果报送至演练资料岗"]:
            conflict=deepcopy(data)
            conflict["references"][0]["text"]+="。"+negative+"。"
            assert _notice_duty_issues(simple,conflict),(doc,negative)
        assert any(x["field"]=="assignment" for x in validate(data,simple+"请各学校开展巡查。")["validation"]["issues"])
    evidence["semantic_negative_tests"]={"doc_types":3,"cases_per_type":14}

if version in ("D-debug2","D-debug3","D-debug4"):
    from copy import deepcopy
    data=replays["field-34"]["input"]
    normalized=json.loads(json.dumps(data,ensure_ascii=False).replace("演练","青松"))
    assert not _notice_duty_issues("并将登记结果报送至青松资料岗。",normalized)
    other=deepcopy(normalized)
    other["references"][0]["text"]+="。请将巡查记录交青松乡资料岗。"
    assert "岗位指代不明" in str(_notice_duty_issues("并将登记结果报送至青松资料岗。",other))
    assert _notice_duty_issues("并将登记结果报送至财政局资料岗。",normalized)
    assert not _notice_duty_issues("并将登记结果报送至资料岗。",normalized)
    defined=deepcopy(normalized)
    defined["references"][0]["text"]+="。台账服务岗位（以下简称资料岗）。"
    assert not _notice_duty_issues("并将登记结果报送至台账服务岗位。",defined)
    unrelated=deepcopy(normalized)
    unrelated["references"][0]["text"]+="。巡查记录不需报送。"
    assert not _notice_duty_issues("并将登记结果报送至青松资料岗。",unrelated)
    mixed=deepcopy(normalized)
    mixed["references"][0]["text"]+="。请将巡查清单报送至审核岗。登记结果无需报送。"
    assert not _notice_duty_issues("请将巡查清单报送至审核岗。",mixed)
    assert _notice_duty_issues("并将登记结果报送至青松资料岗。",mixed)
    assert _notice_duty_issues("并将登记结果报送至青松资料岗。另将巡查清单上报至监督局。",normalized)
    approved=deepcopy(normalized)
    approved["references"][0]["text"]+="。请将巡查清单报送至审核岗。"
    assert not _notice_duty_issues("并将登记结果报送至青松资料岗。请将巡查清单报送至审核岗。",approved)
    ambiguous=deepcopy(normalized)
    ambiguous["elements"]["issuing_agency"]="远山县材料中心"
    assert "岗位指代不明" in str(_notice_duty_issues("并将登记结果报送至青松资料岗。",ambiguous))
    evidence["independent_scope_checks"]=11

if version in ("D-debug3","D-debug4"):
    frozen_path=campaign/"field/materials-v2.json"
    assert hashlib.sha256(frozen_path.read_bytes()).hexdigest()=="44aa3fa0153e6f6671f4d8d8f38ccc3d14948216a657cf10eef0e7208b14cc8c"
    frozen={r["id"]:r["input"] for r in json.loads(frozen_path.read_bytes())}
    from copy import deepcopy
    for key in ("diag-04","diag-19"):
        data=frozen[key]
        assert not _notice_duty_issues("并将登记结果报送至演练资料岗。",data)
        assert _notice_duty_issues("请每周报送进展情况。",data)
        both=_notice_duty_issues("并将登记结果报送至演练资料岗。请每周报送进展情况。",data)
        assert len(both)==1 and "进展情况" in both[0]["message"],both
        for negative in ("无需将登记结果报送","登记结果无需报送"):
            clone=deepcopy(data)
            clone["references"][0]["text"]+="。"+negative+"。"
            assert _notice_duty_issues("并将登记结果报送至演练资料岗。",clone)
        clone=deepcopy(data)
        clone["references"][0]["text"]+="。不要求每周报送登记结果。"
        assert not _notice_duty_issues("并将登记结果报送至演练资料岗。",clone)
        assert _notice_duty_issues("请每周将登记结果报送至演练资料岗。",clone)
    evidence["frozen_waiver_cases"]={"ids":["diag-04","diag-19"],"checks_each":7}
if version=="D-debug4":
    data=frozen["diag-04"]
    supported="请将巡查清单报送至审核岗。"
    current="并将登记结果报送至演练资料岗。"
    cases=[]
    for prohibition in ("免报登记结果。","登记结果免报。","无需报送登记结果。"):
        clone=deepcopy(data)
        clone["references"][0]["text"]+="。"+supported+prohibition
        blocked=_notice_duty_issues(current,clone)
        assert len(blocked)==1 and "免报" in blocked[0]["message"],(prohibition,blocked)
        assert not _notice_duty_issues(supported,clone)
        cases.append({"waiver":prohibition,"forbidden":blocked,"unrelated_authorized":True})
    for limited in ("每周免报登记结果。","登记结果每周免报。"):
        clone=deepcopy(data)
        clone["references"][0]["text"]+="。"+supported+limited
        assert not _notice_duty_issues(current,clone) and not _notice_duty_issues(supported,clone)
        assert _notice_duty_issues("请每周将登记结果报送至演练资料岗。",clone)
        cases.append({"waiver":limited,"weekly_blocked":True,"one_time_authorized":True,"unrelated_authorized":True})
    evidence["waiver_object_scope"]=cases
historical_controls=[]
for row in json.loads((campaign/"qa/D/grounding/historical-replay.json").read_bytes()):
    source=campaign.parent/row["input_path"]
    raw=campaign.parent/row["draft_path"]
    assert hashlib.sha256(source.read_bytes()).hexdigest()==row["input_sha256"]
    assert hashlib.sha256(raw.read_bytes()).hexdigest()==row["draft_sha256"]
    data=json.loads(source.read_bytes())
    issues=validate(data,raw.read_text("utf8"),False)["validation"]["issues"]
    before={issue["field"] for issue in row["validation"]["issues"]}
    after={issue["field"] for issue in issues}
    assert before==after,(row["case"],before,after)
    historical_controls.append({"case":row["case"],"run":row["run"],"issues":sorted(after)})
evidence["eight_archived_drafts"]=historical_controls

(root/"qa"/version/"semantic.json").write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding="utf8")
