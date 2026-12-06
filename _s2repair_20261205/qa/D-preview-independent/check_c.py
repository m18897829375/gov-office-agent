import json,os,sys,threading,tempfile,time,socket,shutil
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
here=Path(__file__).resolve().parent; project=here.parents[1]/"qa/D/preflight-source/harness-v1"
sys.path[:0]=[str(project/"tests"),str(project),str(project/"src")]
import test_dsh_generator as base
from fastapi.staticfiles import StaticFiles
import uvicorn,httpx
from playwright.sync_api import sync_playwright
root=Path(tempfile.mkdtemp(prefix="case-",dir=here))
os.environ.update(BIZ_API_KEY="clerk-key",BIZ_RUN_DIR=str(root/"biz"),BIZ_LINKS_PATH=str(root/"links.ndjson"))
base.KEYS["other-clerk"] = {**base.KEYS["clerk-key"],"user_id":"clerk-other"}
base.KEYS["other-tenant"] = {**base.KEYS["clerk-key"],"tenant_id":"t2"}
rt,internal=base.build_client(root)
svc=internal.app.state.gov.scenarios.service();server=base.load_server();fake=base.FakeDSH(server,internal)
gen=base.make_generator(internal,root,fake);svc._generator=gen;svc._dsh_root=gen.run_dir
original_write_session=fake._write_session
def native_fixture(env,sid):
 original_write_session(env,sid)
 path=Path(env["DSH_HOME"])/"sessions/ws-test"/sid/"session.v4.jsonl"
 lines=path.read_text(encoding="utf8").splitlines()
 h=json.loads(lines[0]);h["id"]=sid if mode!="badnative" else "session-wrong"
 lines[0]=json.dumps(h);path.write_text("\n".join(lines)+"\n",encoding="utf8")
fake._write_session=native_fixture
mode="interrupted";starts=0; entered=threading.Event();resume=threading.Event()
def act(contract):
 return server.biz_draft_write(task_id=contract["task_id"],content=base.content_for("S2"),revision=1,assemble=True,source="generated",_dsh={"session_id":contract["token"],"call_id":contract["call_id"]})
server.set_http_client(internal);fake._act=act
def inject(*args,**kwargs):
 global starts
 starts+=1
 if mode=="slow":
  entered.set();assert resume.wait(15)
 if mode=="zero":
  return b"",b"no writes",1,False,"",0.01
 stdout,stderr,code,timed,e,sec=fake(*args,**kwargs)
 if mode=="success":return stdout,stderr,code,timed,e,sec
 logs=[json.loads(line) for line in stdout.splitlines()]
 for row in logs:
  if row.get("callId")=="call-write" and row.get("type")=="tool_result":
   body=json.loads(row["result"])
   if mode=="replay":body["replay"]=True
   if mode=="baddigest":body["artifact"]["sha256"]="sha256:"+"0"*64
   row["result"]=json.dumps(body)
 if mode=="duplicate":
  duplicate=next(row.copy() for row in logs if row.get("type")=="tool_result" and row.get("callId")=="call-write")
  logs.extend([{"type":"tool_call","callId":"extra","tool":"mcp__business__biz_draft_write","input":{}},{**duplicate,"callId":"extra"}])
 if mode=="already_submitted":
  contract=fake.calls[-1]
  ack=server.biz_draft_submit(task_id=contract["task_id"],revision=1,_dsh={"session_id":contract["token"],"call_id":contract["call_id"]})
  assert ack["ok"],ack
 if mode=="multi":
  contract=fake.calls[-1]
  out=server.biz_revision_revise(task_id=contract["task_id"],content=base.content_for("S2")+"\n补充核对。",new_revision=2,assemble=True,_dsh={"session_id":contract["token"],"call_id":contract["call_id"]})
  assert out["ok"],out
  logs.extend([{"type":"tool_call","callId":"call-r2","tool":"mcp__business__biz_revision_revise","input":{}},
               {"type":"tool_result","callId":"call-r2","status":"completed","result":json.dumps(out)}])
 return ("\n".join(json.dumps(r) for r in logs)+"\n").encode(),b"injected DSH interruption after MCP write",1,False,"",0.02
base.run_task._execute=inject
app=internal.app;app.mount("/",StaticFiles(directory=str(project/"web"),html=True))
sock=socket.socket();sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
uv=uvicorn.Server(uvicorn.Config(app,log_level="error"));th=threading.Thread(target=uv.run,kwargs={"sockets":[sock]},daemon=True);th.start()
while not uv.started:time.sleep(.05)
url=f"http://127.0.0.1:{port}"
client=httpx.Client(base_url=url,trust_env=False,timeout=30)
body={"scenario":"S2","input":base.fixture("s2_demo.json")["input"]}
def post(k,b=None):return client.post("/v1/scenarios/tasks",json=b or body,headers={**base.CLERK,"Idempotency-Key":k})
report={}
try:
 answer=post("interrupt");print(answer.status_code,answer.text[:450],flush=True);assert answer.status_code==201 and answer.json()["generation_status"]=="interrupted"
 a=answer.json();tid=a["task_id"];view=client.get("/v1/scenarios/tasks/"+tid,headers=base.CLERK).json()
 assert view["head"]["content"]==a["content"] and len(view["revisions"])==1 and not view["reviews"] and view["interrupted_creation"]["revision"]==1
 assert post("interrupt").json()==a and starts==1
 assert post("interrupt",{**body,"title":"changed"}).status_code==409
 assert client.get("/v1/scenarios/tasks/"+tid).status_code==401
 report["after_write"]=dict(task_id=tid,sha=a["artifact_digest"],session=a["dsh_session_id"],error=a["generation_error"]["code"],revision=1,review_count=0)
 from gov_harness.models import content_digest
 store=internal.app.state.gov.api
 actor_scope="scenario_tasks:"+content_digest(["t1","clerk-01"])
 for account in ["other-clerk","other-tenant"]:
  assert client.get("/v1/scenarios/tasks/"+tid,headers={"Authorization":"Bearer "+account}).status_code in (403,404)
  denied=client.post("/v1/scenarios/tasks",json=body,headers={"Authorization":"Bearer "+account,"Idempotency-Key":"interrupt"})
  assert denied.status_code>=400 and a["content"] not in denied.text
 store.idempotency_put("scenario_tasks","old-good",content_digest(body),tid,a)
 assert post("old-good").json()==a
 assert post("old-good",{**body,"title":"old differently"}).status_code==409
 open_url="/v1/scenarios/tasks/open"
 open_key={**base.CLERK,"Idempotency-Key":"legacy-open"}
 opened=client.post(open_url,json=body,headers={**base.CLERK,"Idempotency-Key":"seed-open"}).json()
 store.idempotency_put("scenario_open","legacy-open",content_digest(body),opened["task_id"],opened)
 legacy_open=client.post(open_url,json=body,headers=open_key)
 assert legacy_open.status_code==200 and legacy_open.json()==opened
 assert client.post(open_url,json={**body,"title":"changed"},headers=open_key).status_code==409
 other_open=client.post(open_url,json=body,headers={"Authorization":"Bearer other-clerk","Idempotency-Key":"legacy-open"})
 assert other_open.status_code==201 and other_open.json()["task_id"]!=opened["task_id"]
 store.idempotency_put(actor_scope,"abandoned",content_digest(body),None,{"phase":"running"})
 assert post("abandoned").status_code==502
 store.idempotency_put(actor_scope,"abandoned-with-draft",content_digest(body),tid,{"phase":"running"})
 assert post("abandoned-with-draft").status_code==502
 store.record_creation(actor_scope,"interrupt",tid,{"phase":"running"})
 assert post("interrupt").json()["generation_status"]=="interrupted"
 mode="multi"
 multi=post("multi");print("multi",multi.status_code,multi.text[:120])
 assert multi.status_code==201 and multi.json()["revision"]==2 and multi.json()["review_id"] is None
 report["recovered_revision_2"]=multi.json()["artifact_digest"]
 mode="already_submitted";answered=post(mode)
 assert answered.status_code==201 and answered.json()["review_id"] and answered.json()["state"]=="pending_review"
 checked=client.get("/v1/scenarios/tasks/"+answered.json()["task_id"],headers=base.CLERK).json()
 assert len(checked["reviews"])==1 and checked["pending_review"]["revision"]==answered.json()["revision"]
 for mode in ["zero","replay","baddigest","badnative","duplicate"]:
  q=post(mode);assert q.status_code==502,(mode,q.text);assert post(mode).status_code==502
 mode="success";q=post("success");assert q.status_code==201 and q.json()["task_id"]!=tid
 mode="slow"
 with ThreadPoolExecutor(2) as ex:
  before=starts; first=ex.submit(post,"parallel");assert entered.wait(8);inflight=post("parallel");assert inflight.status_code==409;resume.set();x=first.result();assert x.status_code==201 and post("parallel").json()["task_id"]==x.json()["task_id"] and starts==before+1
 report["parallel_start_count"]=1
 mode="interrupted"
 with sync_playwright() as pw:
  executable=next((f for f in [Path(os.environ["PROGRAMFILES(X86)"])/"Microsoft/Edge/Application/msedge.exe",Path(os.environ["PROGRAMFILES"])/"Google/Chrome/Application/chrome.exe"] if f.exists()),None)
  browser=pw.chromium.launch(headless=True,executable_path=str(executable) if executable else None);page=browser.new_page();page.goto(url);page.locator("#load-sample").click();page.wait_for_function("document.querySelector('#create-status').textContent.includes('已载入')")
  page.locator("#create-draft").click();page.wait_for_url("**/task.html?id=**");page.locator("#generation-interrupted").wait_for();report["browser_warning"]=page.locator("#generation-interrupted").inner_text();page.reload();page.locator("#generation-interrupted").wait_for()
  page.screenshot(path=str(here/"interrupted-browser.png"))
  # Drop the response only after the real business server has committed the task.
  page.goto(url);page.locator("#load-sample").click()
  page.wait_for_function("document.querySelector('#create-status').textContent.includes('已载入')")
  captures=[]
  def drop(route):
   answer=route.fetch();captures.append((route.request.headers["idempotency-key"],answer.json()["task_id"]))
   route.abort()
  pattern="**/v1/scenarios/tasks";page.route(pattern,drop,times=1)
  before=starts;page.locator("#create-draft").click();page.get_by_text("创建失败：",exact=False).first.wait_for()
  page.reload();page.locator("#load-sample").click()
  page.wait_for_function("document.querySelector('#create-status').textContent.includes('已载入')")
  with page.expect_response(lambda x:x.request.method=="POST" and x.url.endswith("/v1/scenarios/tasks")) as retry:
   page.locator("#create-draft").click()
  returned=retry.value
  assert returned.status==200 and returned.request.headers["idempotency-key"]==captures[0][0] and starts==before+1
  page.wait_for_url("**/task.html?id="+captures[0][1]+"&recovered=1")
  report["browser_lost_response_then_reload_replay"]=True
  mode="success"
  page.goto(url);page.locator("#load-sample").click()
  page.wait_for_function("document.querySelector('#create-status').textContent.includes('已载入')")
  page.evaluate("Object.defineProperty(window.crypto, 'subtle', {value: undefined, configurable: true})")
  before=starts
  page.evaluate("document.querySelector('#create-draft').click();document.querySelector('#create-draft').click()")
  page.wait_for_url("**/task.html?id=**");assert starts==before+1
  assert page.locator("#generation-interrupted").count()==0
  report.update(browser_http_fallback_doubleclick_one_start=True,negative_receipts=["wrong_sha","replay","native_session_mismatch","zero_write","multiple_original_receipts"],legacy_open_and_create_replayed=True,other_tenant_and_creator_hidden=True,orphaned_claim_terminal=True)
  browser.close()
 print(report);(here/"api-browser-evidence.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
finally:
 uv.should_exit=True;th.join(timeout=5);client.close()

