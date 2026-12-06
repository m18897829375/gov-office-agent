"""Offline Edge + production UI/API/MCP/SQLite; deterministic stand-in only for DSH inference."""
import json, os, socket, sys, threading, time, tempfile
from pathlib import Path
from unittest.mock import patch

here = Path(__file__).resolve().parent
project = here.parents[2] / "D/harness-v1"
sys.path[:0] = [str(project/"tests"), str(project), str(project/"src")]
from playwright.sync_api import sync_playwright
from fastapi.staticfiles import StaticFiles
import uvicorn
import test_dsh_generator as base
from test_notice_first_draft import notice

root=Path(tempfile.mkdtemp(dir=here))
os.environ.update(BIZ_API_KEY="clerk-key", BIZ_RUN_DIR=str(root/"biz"), BIZ_LINKS_PATH=str(root/"links.ndjson"))
rt, client=base.build_client(root)
app=client.app
service=app.state.gov.scenarios.service()
server=base.load_server()
server.set_http_client(client)
mode="missing"
class Runner(base.FakeDSH):
    def _act(self, c):
        if c["stage"]=="initial":
            body="请开展巡查。" if mode in {"crash","before"} else "请整理现有资料。"
            return server.biz_draft_write(task_id=c["task_id"],content=body,
                       _dsh={"session_id":c["token"],"call_id":c["call_id"]})
        return server.biz_revision_revise(task_id=c["task_id"],content="请整理现有资料。",
                       _dsh={"session_id":c["token"],"call_id":c["call_id"]})
    def __call__(self,command,*,cwd,env,prompt_bytes,timeout_s):
        if mode=="before" and json.loads(env.get("DSH_S2_WRITE_SCOPE","{}")).get("stage")=="revise":
            return b"",b"offline injected failure before writing r2",1,False,"",0.02
        with patch.dict(os.environ, {"DSH_S2_WRITE_SCOPE":env.get("DSH_S2_WRITE_SCOPE","")}):
            out=super().__call__(command,cwd=cwd,env=env,prompt_bytes=prompt_bytes,timeout_s=timeout_s)
        if mode=="crash" and self.calls[-1]["stage"]=="revise":
            return out[0],b"offline injected failure after writing r2",1,False,"",0.02
        return out
    def _write_session(self,env,sid):
        super()._write_session(env,sid)
        path=Path(env["DSH_HOME"])/"sessions/ws-test"/sid/"session.v4.jsonl"
        lines=path.read_text("utf8").splitlines()
        lines[0]=json.dumps({**json.loads(lines[0]),"id":sid})
        path.write_text("\n".join(lines)+"\n","utf8")
runner=Runner(server,client)
generator=base.make_generator(client,root,runner)
service._generator=generator
service._dsh_root=generator.run_dir
base.run_task._execute=runner
app.mount("/",StaticFiles(directory=str(project/"web"),html=True))
sock=socket.socket()
sock.bind(("127.0.0.1",0))
uv=uvicorn.Server(uvicorn.Config(app,log_level="error"))
thread=threading.Thread(target=uv.run,kwargs={"sockets":[sock]},daemon=True)
thread.start()
while not uv.started:time.sleep(.03)
url=f"http://127.0.0.1:{sock.getsockname()[1]}"
report={}
try:
 with sync_playwright() as pw:
    browser=pw.chromium.launch(headless=True,executable_path=str(Path(os.environ["PROGRAMFILES(X86)"])/"Microsoft/Edge/Application/msedge.exe"))
    page=browser.new_page()
    page.goto(url)
    for field,value in {"issuing_agency":"测试县文化局","main_recipient":"各服务站","subject":"整理现有资料","contact_name":"联络岗","contact_phone":"1234"}.items():
        page.locator("#"+field).fill(value)
    page.locator("#doc_type").select_option("请示")
    page.locator("#basis-required").check()
    with page.expect_response(lambda x:x.request.method=="POST" and x.url.endswith("/v1/scenarios/tasks")) as created:
        page.locator("#create-draft").click()
    assert created.value.status==201
    page.wait_for_url("**/task.html?id=**")
    from urllib.parse import urlparse,parse_qs
    task=parse_qs(urlparse(page.url).query)["id"][0]
    page.get_by_text("依据待补：",exact=False).first.wait_for()
    page.locator("#manual-content").wait_for()
    page.screenshot(path=str(here/"pending-basis.png"))
    base_url="/v1/scenarios/tasks/"+task
    headers=base.CLERK
    for options in [{},{"gateway":True,"expected_revision":1}]:
        assert client.post(base_url+"/submit",json=options,headers=headers).status_code==409
    report["missing_basis"]={"task":task,"revision":1,"warning":page.locator(".evidence-note").inner_text(),"both_submit":409}
    res=client.post(base_url+"/materials",json={"name":"归档办法.txt","text":"第三条 收集资料并归档。"},headers=headers)
    assert res.status_code==200,res.text
    prev=page.locator("#manual-content").input_value()
    page.locator("#manual-content").fill(prev.replace("请整理现有资料。","根据《归档办法》第三条，请整理现有资料。"))
    page.get_by_text("保存为新草稿",exact=True).click()
    page.wait_for_function("document.querySelector('.evidence-note')?.textContent.includes('版本 r2')")
    r=client.get(base_url+"/revisions/2",headers=headers).json()
    assert r["validation"]["ok"] and r["output"]["basis_evidence"][0]["kind"]=="source_article", r
    assert client.post(base_url+"/submit",json={"expected_revision":2},headers=headers).status_code==200
    report["after_edit"]={"revision":2,"hash":r["artifact_digest"],"evidence":r["output"]["basis_evidence"]}
    mode="crash"
    body={"scenario":"S2","input":notice()}
    key={**headers,"Idempotency-Key":"offline-grounded-repair-interrupt"}
    ans=client.post("/v1/scenarios/tasks",json=body,headers=key)
    assert ans.status_code==201,ans.text
    result=ans.json()
    assert result["revision"]==2 and result["generation_status"]=="interrupted",result
    view=client.get("/v1/scenarios/tasks/"+result["task_id"],headers=headers).json()
    assert len(view["revisions"])==2 and view["head"]["artifact_digest"]==result["artifact_digest"]
    assert client.post("/v1/scenarios/tasks",json=body,headers=key).json()==result
    assert [c["stage"] for c in runner.calls]==["initial","initial","revise"]
    page.goto(url+"/task.html?id="+result["task_id"]);page.locator("#generation-interrupted").wait_for()
    report["failed_after_r2"]={k:result[k] for k in ("task_id","revision","state","generation_status","generation_error","artifact_digest","dsh_session_id")}
    report["failed_after_r2"]["workbench_warning"]=page.locator("#generation-interrupted").inner_text()
    page.screenshot(path=str(here/"interrupted-r2.png"))
    mode="before"
    key={**headers,"Idempotency-Key":"offline-grounded-repair-failed-before-write"}
    answer=client.post("/v1/scenarios/tasks",json=body,headers=key)
    assert answer.status_code==201,answer.text
    before=answer.json()
    assert before["generation_status"]=="interrupted" and before["revision"]==1,before
    page.goto(url+"/task.html?id="+before["task_id"]);page.locator("#generation-interrupted").wait_for()
    page.reload();page.locator("#generation-interrupted").wait_for()
    report["failed_before_r2"]={k:before[k] for k in ("task_id","revision","state","generation_status","generation_error","artifact_digest","dsh_session_id")}
    report["failed_before_r2"]["after_reload"]=page.locator("#generation-interrupted").inner_text()
    browser.close()
 (here/"browser-evidence.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),"utf8")
 print("PASS: missing evidence stays editable, manual r2 validated; interrupted DSH r2 recovered and replayed")
finally:
 uv.should_exit=True
 thread.join(8)
 rt.close()
