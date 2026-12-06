"""Offline socket / Edge probe. Only the DSH process executor is replaced."""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parent
version = sys.argv[1]
fixed = version in ("D-entry","D-debug","D-debug2","D-debug3","D-debug4")
parent = version[0]
source = (root if fixed else root.parent) / version
manifest = (root / "qa" / parent if fixed else root.parent / "qa" / parent) / "sha256.json"
if version in ("D-debug","D-debug2","D-debug3","D-debug4"): manifest = root/"qa"/version/"sha256.json"
evidence = {"version": version, "offline_injected": True, "requests": []}
temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
work = Path(temp.name)
h = work / "harness-v1"
import hashlib
for rel, digest in json.loads(manifest.read_bytes()).items():
    if rel.startswith("harness-v1/") and "runs" not in Path(rel).parts:
        src = source / rel
        assert hashlib.sha256(src.read_bytes()).hexdigest() == digest
        dst = work / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
sys.path[:0] = [str(h),str(h/"src"),str(h/"tests")]
for k in tuple(os.environ):
    if k.startswith(("GOV_", "DSH_", "BIZ_", "OPENAI_", "DEEPSEEK_")):
        os.environ.pop(k)
from scripts import web_server as web
from scenarios.e2e.run_e2e import serve_uvicorn
from test_dsh_generator import FakeDSH, load_server, fixture
from test_notice_first_draft import notice
from dsh import setup_home, run_task
from playwright.sync_api import sync_playwright

keys = dict(web.DEV_KEYS)
keys["second-tenant"] = {**keys["clerk-key"], "tenant_id":"tenant-2"}
os.environ.update(GOV_SCENARIO_RUN_ROOT=str(work/"rt"), GOV_API_KEYS=json.dumps(keys),
                  GOV_DSH_REPO=str(h), BIZ_API_KEY="clerk-key", BIZ_RUN_DIR=str(work/"biz"))
for engine in ["fixture","real"]:
    app, rt, _ = web.build_app(engine_kind=engine)
    assert not app.state.gov.scenarios.service().supports_creation_recovery("S2")
    rt.close()
holder = {"ready_wait_s":0}
app,rt,run_root = web.build_app(engine_kind="dsh", dsh_holder=holder)
service = app.state.gov.scenarios.service()
assert isinstance(service.generator, web.DSHGeneratorProxy)
assert not service.supports_creation_recovery("S2")
holder["generator"] = type("Pretender", (), {"kind":"dsh", "has_native_generator":lambda self:True})()
assert not service.supports_creation_recovery("S2")
home = work/"dsh-home"
setup_home.setup(home)
server = load_server()

class Executor(FakeDSH):
    @staticmethod
    def _write_session(env, session_id):
        FakeDSH._write_session(env, session_id)
        path=Path(env["DSH_HOME"])/"sessions"/"ws-test"/session_id/"session.v4.jsonl"
        lines=path.read_text("utf8").splitlines()
        lines[0]=json.dumps({**json.loads(lines[0]), "id":session_id})
        path.write_text("\n".join(lines)+"\n",encoding="utf8")
    mode = "normal"
    def __call__(self, command, *, cwd, env, prompt_bytes, timeout_s):
        self.ghost_write = self.mode == "tenant"
        with patch.dict(os.environ, {"DSH_S2_WRITE_SCOPE":env.get("DSH_S2_WRITE_SCOPE","")}):
            result = super().__call__(command, cwd=cwd, env=env, prompt_bytes=prompt_bytes, timeout_s=timeout_s)
        if self.mode in {"chain","series"}:
            events=[json.loads(line) for line in result[0].splitlines()]
            events=[e for e in events if e.get("callId") not in ("call-submit","call-write")]
            writes=[]
            for idx,(tool,args,response) in enumerate(self.receipts):
                call="offline-write-"+str(idx)
                writes.extend([{"type":"tool_call","callId":call,"tool":"mcp__business__"+tool,"input":args},
                               {"type":"tool_result","callId":call,"status":"completed","result":json.dumps(response,ensure_ascii=False)}])
            events[2:2]=writes
            result=(("\n".join(json.dumps(e,ensure_ascii=False) for e in events)+"\n").encode(),*result[1:])
        if self.mode in {"after","missing","tenant","series","chain"}:
            stdout,stderr,_,_,error,elapsed = result
            if self.mode == "missing":
                stdout = b'\n'.join(x for x in stdout.splitlines() if b'call-write' not in x)
            return stdout, b"offline injected interruption", 1, False,error,elapsed
        return result
    def _act(self, contract):
        if self.mode.startswith("case:"):
            self.server.set_http_client(self.client)
            task=contract["task_id"]
            body=replays[self.mode[5:]]["head"]["output"]["model_raw"]
            fn=server.biz_draft_write if contract["stage"]=="initial" else server.biz_revision_revise
            result=fn(task_id=task,content=body)
            assert result["ok"],result
            return result
        if self.mode=="chain":
            server.set_http_client(self.client)
            self.receipts=[]
            task=contract["task_id"]
            for step in chain:
                args={**step["input"],"task_id":task}
                args["_dsh"]={"session_id":contract["token"],"call_id":str(args["_dsh"]["call_id"]).replace(chain_task,task)}
                result=server.biz_draft_write(**args)
                self.receipts.append(("biz_draft_write",args,result))
            good=[r for _,_,r in self.receipts if r["ok"]]
            rejected=[r for _,_,r in self.receipts if not r["ok"]]
            if version in ("D-debug","D-debug2","D-debug3","D-debug4"):
                assert all("保留草稿并结束" in r["error"]["message"] for r in rejected),rejected
                assert [r["revision"] for r in good]==[1,2] and all(r["error"]["status"]==409 for r in rejected)
            evidence["raw_field34_chain"]={"requested":len(chain),"stored":[r["revision"] for r in good],"conflicts":len(rejected)}
            return good[-1]
        if self.mode in ("manual","material","cross"):
            server.set_http_client(self.client)
            task=contract["task_id"]
            first=server.biz_draft_write(task_id=task,content="请整理现有资料。")
            assert first["ok"]
            headers={"Authorization":"Bearer clerk-key"}
            if self.mode=="manual":
                response=self.client.post(f"/v1/scenarios/tasks/{task}/revise",headers=headers,
                    json={"mode":"manual","content":"由人工另行核对。","expected_revision":1})
                assert response.status_code==200,response.text
            elif self.mode=="material":
                response=self.client.post(f"/v1/scenarios/tasks/{task}/materials",headers=headers,
                    json={"name":"补充材料.txt","text":"附加材料"})
                assert response.status_code==200,response.text
            scope=json.loads(os.environ["DSH_S2_WRITE_SCOPE"])
            if self.mode=="cross": scope["session_token"] += "other"
            with patch.dict(os.environ,{"DSH_S2_WRITE_SCOPE":json.dumps(scope)}):
                blocked=server.biz_draft_write(task_id=task,content="请重新整理资料。",revision=2)
            assert blocked["error"]["status"]==409,blocked
            evidence.setdefault("race_guard",{})[self.mode]=blocked["error"]["message"]
            return first
        if self.mode == "series":
            self.server.set_http_client(self.client)
            task=contract["task_id"]
            one=server.biz_draft_write(task_id=task,content="请整理现有资料。",revision=1)
            self.receipts=[("biz_draft_write",{"task_id":task,"content":"请整理现有资料。","revision":1},one)]
            assert one["ok"] and one["revision"]==1,one
            two=server.biz_revision_revise(task_id=task,content="请核对并整理现有资料。",new_revision=2)
            self.receipts.append(("biz_revision_revise",{"task_id":task,"content":"请核对并整理现有资料。","new_revision":2},two))
            assert two["ok"] and two["revision"]==2,two
            for rev,content in [(3,"请核对并整理现有资料。"),(18,"请整理现有资料。"),(None,"请核对并整理现有资料。")]:
                repeat=server.biz_draft_write(task_id=task,content=content,revision=rev)
                self.receipts.append(("biz_draft_write",{"task_id":task,"content":content,"revision":rev},repeat))
                assert repeat["error"]["status"]==409 and "相同正文" in str(repeat),repeat
            evidence["series"]={"accepted":[1,2],"refused":[3,18,"next"]}
            return two
        if self.ghost_write or contract["scenario"] != "S2":
            return super()._act(contract)
        server.set_http_client(self.client)
        task = contract["task_id"]
        link = {"session_id": contract["token"], "call_id":contract["call_id"]}
        if contract["stage"] == "revise":
            result = server.biz_revision_revise(task_id=task,content="请整理现有资料。",_dsh=link)
        else:
            content = "请开展巡查。" if self.mode=="repair" else "请整理现有资料。"
            result = server.biz_draft_write(task_id=task,content=content,_dsh=link)
        assert result["ok"], result
        return result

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

with serve_uvicorn(app) as url, sync_playwright() as pw:
    os.environ["BIZ_API_BASE"] = url
    generator, client = web.build_dsh_generator(base_url=url,run_root=run_root,dsh_home=home)
    holder["generator"] = generator
    assert service.supports_creation_recovery("S2") == fixed
    assert not any(service.supports_creation_recovery(s) for s in ("S1","S3"))
    executor = Executor(server,client)
    browser = pw.chromium.launch(channel="msedge", headless=True, args=["--disable-background-networking"])
    page = browser.new_page()
    page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url+"/") else route.abort())
    page.goto(url + "/")
    def post(key, scenario="S2", actor="clerk-key", modified=False):
        data = notice() if scenario == "S2" else fixture(scenario.lower()+"_demo.json")["input"]
        body = {"scenario":scenario,"input":data}
        if key=="field34-chain": body["input"]=replays["field-34"]["input"]
        if key in replays: body["input"]=replays[key]["input"]
        if modified: body["title"] = "不同标题"
        code, result = page.evaluate("""async ([k,actor,body])=>{
          const r=await fetch('/v1/scenarios/tasks',{method:'POST',headers:{'Authorization':'Bearer '+actor,'Idempotency-Key':k,'Content-Type':'application/json'},body:JSON.stringify(body)});
          return [r.status,await r.json()]}""",[key,actor,body])
        evidence["requests"].append({"key":key,"mode":executor.mode,"actor":actor,"http":code,
            "task_id":result.get("task_id"),"revision":result.get("revision"),"generation_status":result.get("generation_status"),
            "error":result.get("error"),"executions":len(executor.calls)})
        return code,result
    with patch.object(run_task, "_execute", executor):
        denied=page.evaluate("""async ()=>(await fetch('/v1/scenarios/tasks',{method:'POST',
            headers:{'Content-Type':'application/json','Idempotency-Key':'offline-unauth'},body:'{}'})).status""")
        assert denied==401 and not executor.calls
        evidence["unauthenticated_401"]=denied
        code,normal = post("normal")
        assert code == 201, normal
        code,replay = post("normal")
        assert code == 200 and normal["task_id"] == replay["task_id"]
        assert post("normal",modified=True)[0] == 409
        executor.mode = "after"
        code,rec = post("cut")
        assert code == (201 if fixed else 502), rec
        if fixed:
            assert rec["generation_status"]=="interrupted" and rec["dsh_session_id"]
            n=len(executor.calls)
            code,same=post("cut")
            assert code==200 and same["task_id"]==rec["task_id"] and len(executor.calls)==n
        executor.mode="missing"
        assert post("missing")[0]==502
        missing_task=executor.calls[-1]["task_id"]
        from test_dsh_generator import _clerk_subject
        head=service.review.get_task(missing_task,_clerk_subject(),include_content=True)["head"]
        assert head["content"] and head["revision"]==1
        evidence["missing_receipt_has_stored_revision"]=1
        n=len(executor.calls)
        assert post("missing")[0]==502 and len(executor.calls)==n+(not fixed)
        if fixed:
            executor.mode="tenant"
            code,result=post("normal",actor="second-tenant")
            assert code>=400 and result.get("task_id")!=normal["task_id"]
            from gov_harness.models import content_digest
            one=app.state.gov.api.idempotency_get("scenario_tasks:"+content_digest(["t1","clerk-01"]),"normal")
            two=app.state.gov.api.idempotency_get("scenario_tasks:"+content_digest(["tenant-2","clerk-01"]),"normal")
            assert one["resource_id"] and two["resource_id"] and one["resource_id"]!=two["resource_id"]
            evidence["tenant_scope_distinct"]=True
        executor.mode="normal"
        for scene in ["S1","S3"]:
            code,result=post(scene,scene)
            assert code==201,result
        if parent=="D":
            executor.mode="repair"
            n=len(executor.calls)
            code,result=post("repair")
            assert code==201,result
            stages=[c["stage"] for c in executor.calls[n:]]
            assert stages==(["initial","revise"] if fixed else ["initial"]), (stages,result)
            evidence["repair_stages"]=stages
            if fixed:
                task=result["task_id"]
                from test_dsh_generator import _clerk_subject
                a,b=[service.review.get_revision(task,i,_clerk_subject()) for i in (1,2)]
                claim=app.state.gov.api.idempotency_get("s2-directed-revision",task)
                assert claim["body_digest"]==a["content_digest"] and b["parent_revision"]==1
                assert a["dsh_session_id"] and b["dsh_session_id"] and a["dsh_session_id"]!=b["dsh_session_id"]
                assert b["validation"]["ok"]
                assert post("repair")[0]==200 and len(executor.calls)==n+2
                evidence["repair_sessions"]=[a["dsh_session_id"],b["dsh_session_id"]]
        for key in replays:
            executor.mode="case:"+key
            code,result=post(key)
            assert code==201,result
            first=service.review.get_revision(result["task_id"],1,_clerk_subject())
            assert first["output"]["model_raw"]==replays[key]["head"]["output"]["model_raw"]
            assert first["validation"]["issues"]==historical[key]["issues"]
        if version=="D-debug4":
            base_case=deepcopy(frozen["diag-04"])
            base_case["references"][0]["text"]+="。请将巡查清单报送至审核岗。免报登记结果。"
            api_checks=[]
            for id_,raw,forbidden in [("waiver-object","并将登记结果报送至演练资料岗。",True),
                                      ("waiver-other","请将巡查清单报送至审核岗。",False)]:
                raw="请各演练业务组于"+base_case["elements"]["deadline"]+"完成值班簿整理。"+raw
                replays[id_]={"input":base_case,"head":{"output":{"model_raw":raw}}}
                executor.mode="case:"+id_
                code,answer=post(id_)
                assert code==201,answer
                tid=answer["task_id"]
                first=service.review.get_revision(tid,1,_clerk_subject())
                first_issues=first["validation"]["issues"]
                blocked=any(i["field"]=="报送" and "免报" in i["message"] for i in first_issues)
                assert blocked==forbidden,(id_,first_issues)
                assert [i["field"] for i in first_issues]==(["报送"] if forbidden else []),first_issues
                assert first["validation"]["ok"] == (not forbidden)
                if forbidden:
                    gate=client.post(f"/v1/scenarios/tasks/{tid}/submit",headers={"Authorization":"Bearer clerk-key"},
                                     json={"expected_revision":answer["revision"]})
                    assert gate.status_code==409,gate.text
                api_checks.append({"control":id_,"first_revision_issues":first_issues,"first_validation_ok":first["validation"]["ok"],
                                   "invalid_submit_http":409 if forbidden else None})
            evidence["waiver_real_entry"]=api_checks
        if version in ("D-debug","D-debug2","D-debug3","D-debug4"):
            for mode in ("manual","material","cross"):
                executor.mode=mode
                code,result=post(mode)
                assert code in (201,409,502),result
                view=service.review.get_task(executor.calls[-1]["task_id"],_clerk_subject(),include_content=True)
                assert view["current_revision"]==(2 if mode=="manual" else 1)
                if mode=="manual": assert view["head"]["source"]=="manual" and view["head"]["content"]=="由人工另行核对。"
                if mode=="material": assert any(item["text"]=="附加材料" for item in view["input"]["references"])
            executor.mode="series"
            code,result=post("series")
            assert code==201 and result["generation_status"]=="interrupted" and result["revision"]==2,result
            assert result["dsh_session_id"] and service.review.get_task(result["task_id"],_clerk_subject())["current_revision"]==2
            assert post("series")[0]==200
        executor.mode="chain"
        code,result=post("field34-chain")
        assert code==201 and result["generation_status"]=="interrupted",result
        assert result["revision"]==(2 if version in ("D-debug","D-debug2","D-debug3","D-debug4") else 24),result
        page.goto(url+"/")
        data=replays["field-34"]["input"]
        page.select_option("#scenario-select","S2")
        page.select_option("#doc_type",data["doc_type"])
        for key,value in data["elements"].items():
            if key=="contact":
                for field,text in value.items(): page.fill("#contact_"+field,text)
            else: page.fill("#"+key,"\n".join(value) if isinstance(value,list) else value)
        for i,ref in enumerate(data["references"]):
            if i: page.click("#add-reference")
            row=page.locator("[data-reference-row]").nth(i)
            for field,text in ref.items(): row.locator('[data-field="'+field+'"]').fill(text)
        assert page.evaluate("buildInput('S2')")==data
        with page.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/v1/scenarios/tasks")) as made:
            page.click("#create-submit")
        response=made.value
        from gov_harness.models import content_digest
        ui_key=response.request.headers["idempotency-key"]
        stored=app.state.gov.api.idempotency_get("scenario_tasks:"+content_digest(["t1","clerk-01"]),ui_key)
        ui=json.loads(stored["response_json"])["payload"]
        assert response.status==201 and ui["generation_status"]=="interrupted" and ui["revision"]==result["revision"]
        assert response.request.post_data_json==dict(scenario="S2",input=data,submit=True,assemble=True)
        page.wait_for_url("**/task.html?id=**")
        notice=page.locator("#generation-interrupted")
        notice.wait_for()
        editor=page.locator("#manual-content")
        editor.wait_for()
        assert editor.input_value()==ui["content"] and not ui["review_id"]
        page.reload()
        notice.wait_for()
        evidence["natural_workbench"]={"control":"#create-submit","http":response.status,"revision":ui["revision"],
                                      "warning_after_reload":notice.inner_text(),"editor_matches_head":True,
                                      "review_id":ui["review_id"]}
        page.screenshot(path=str(root/"qa"/(version+"-natural-workbench.png")))
    browser.close()
    client.close()
rt.close()
out=root/"qa"/(version+"-natural-probe.json")
out.write_text(json.dumps(evidence,ensure_ascii=False,indent=2),encoding="utf8")
print(out)


