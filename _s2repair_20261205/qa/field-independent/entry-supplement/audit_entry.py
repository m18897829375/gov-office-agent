import json,sqlite3,sys,datetime,hashlib
from pathlib import Path
from contextlib import closing
from collections import Counter
here=Path(__file__).resolve().parent;sys.path.insert(0,str(here.parent))
from audit import receipts,digest
from seals import area,base,field,plan,read,sha
def canonical(o):return digest(json.dumps(o,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode())
def ms(s):
 if isinstance(s,(float,int)):return s
 d=datetime.datetime.fromisoformat(s.replace("Z","+00:00"))
 if not d.tzinfo:d=d.replace(tzinfo=datetime.timezone(datetime.timedelta(hours=8)))
 return d.timestamp()
def audit(root):
 p=read(plan);materials={m["id"]:m for m in read(area/"field/materials-v2.json")};result=[]
 for v in p["candidates"]:
  work=root/v
  if not (work/"binding.json").exists():continue
  bind=read(work/"binding.json");pf=Path(bind["prepared"])/"prepared.json";prep=read(pf);rt=Path(prep["runtime"]);approved=Path(prep["approved_sealed_root"]);live=Path(prep["repo"])
  assert sha(pf)==bind["prepared_sha256"] and prep["version"]==v and "dsh" in prep["argv"]
  for f in ["scripts/web_server.py","scenarios/service.py","scenarios/dsh_generator.py","mcp/business_server.py"]:
   assert sha(live/f)==sha(approved/"harness-v1"/f)
  for cid in p["case_ids"]:
   folder=work/cid
   if not (folder/"end.json").is_file():continue
   e=[json.loads(l) for l in (folder/"timeline.jsonl").read_text(encoding="utf8").splitlines()]
   events=lambda k:[x for x in e if x["kind"]==k]
   first=lambda k:next(iter(events(k)),{})
   key=first("request")["idempotency_key"];t0=first("submit")["ms"];resp=first("http");answer=resp.get("response") or {};detail=read(folder/"detail.json") if (folder/"detail.json").exists() else {}
   ui=read(folder/"ui-evidence.json") if (folder/"ui-evidence.json").is_file() else {}
   inputs=read(folder/"input.json");assert inputs==materials[cid]["input"]
   with closing(sqlite3.connect((rt/"api.db").as_uri()+"?mode=ro",uri=True)) as db:
    reg=db.execute("select scope,body_digest,resource_id,created_at,response_json from api_idempotency where key=? and scope like 'scenario_tasks:%'",(key,)).fetchall()
   assert len(reg)==1
   scope,body,tid,claimed,state=reg[0];state=json.loads(state)
   assert body==canonical({"input":inputs,"scenario":"S2","submit":True,"assemble":True})
   with closing(sqlite3.connect((rt/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
    db.row_factory=sqlite3.Row
    task=dict(db.execute("select * from review_tasks where id=?",(tid,)).fetchone())
    revs=[dict(r) for r in db.execute("select * from revisions where task_id=? order by revision",(tid,))]
    reviews=[dict(r) for r in db.execute("select * from reviews where task_id=?",(tid,))]
   assert scope=="scenario_tasks:"+canonical([task["tenant_id"],task["created_by"]])
   meta=[]
   for fp in (rt/"dsh").glob("*/meta.json"):
    sm=read(fp)
    if sm.get("business_task_id")!=tid:continue
    native=fp.with_name("session.v4.jsonl")
    if native.is_file():
     with native.open(encoding="utf8") as stream:header=json.loads(stream.readline())
     if header.get("id")==sm.get("session_id"):sm["native_created_ms"]=header.get("createdAt")
    meta.append(sm)
   initial=[m for m in meta if m["stage"]=="initial"];op=canonical([scope,key]);bound=(len(initial)==1 and initial[0].get("creation_operation_id")==op)
   native=receipts(rt);good={}
   for r in revs:
    sh=r["artifact_digest"];fp=rt/r["artifact_path"]
    matching={(sh,s["session_id"]) for s in meta if s.get("creation_operation_id")==op and s.get("session_id")}
    candidates=native.get((tid,r["revision"]),set())
    if len(candidates)!=1 or not (matching&candidates) or not fp.is_file():continue
    if sh!=r["content_digest"] or sh!=digest(r["content"].encode()) or sh!=digest(fp.read_bytes()):continue
    good[r["revision"]]=(sh,next(iter(candidates))[1],r["dsh_session_id"],json.loads(r["validation_json"]).get("ok"))
   eb=first("body");er=first("ready");ee=first("editable");rv=eb.get("rev");proved=rv in good and eb.get("task_id")==tid and digest(eb.get("body","").encode())==good[rv][0] and eb.get("session_id")==good[rv][1]==good[rv][2]
   failed=any(m.get("exit_code") not in (0,None) or m.get("timed_out") for m in meta) or resp.get("status") not in (200,201) or answer.get("generation_status")=="interrupted"
   head=task["current_revision"];eligible=failed and bound and head in good and good[head][2] in (None,good[head][1])
   recovered=bool(eligible and answer.get("generation_status")=="interrupted" and answer.get("generation_error") and proved and rv==answer.get("revision")==head)
   g=[{"revision":r,"artifact_sha":sh,"session":sid,"business_bound":bs==sid,"validation_ok":ok} for r,(sh,sid,bs,ok) in sorted(good.items())]
   result.append({"candidate":v,"case":cid,"submitted":t0,"http":resp.get("status"),"http_s":(resp["ms"]-t0)/1000 if resp else None,"generation_status":answer.get("generation_status"),"original_error":(answer.get("generation_error") or answer.get("error") or {}).get("code"),"task":tid,"actor_scoped_digest_matches":True,"operation_bound":bound,"operation_before_session":bool(bound and initial[0].get("native_created_ms") and claimed<=ms(task["created_at"])<=initial[0]["native_created_ms"]/1000),"native_initial":initial[0]["session_id"] if initial else None,"sessions":[{"stage":m["stage"],"sid":m["session_id"],"exit":m["exit_code"],"op_matches":m.get("creation_operation_id")==op,"target":m.get("target_revision")} for m in meta],"persisted_versions":len(revs),"receipt_verified":g,"front_rev":rv,"strict_body":bool(proved),"body_s":(eb["ms"]-t0)/1000 if proved else None,"editable":bool(proved and ee.get("rev")==rv),"ready":bool(proved and er.get("rev")==rv and good[rv][3]),"ready_s":(er["ms"]-t0)/1000 if proved and er.get("rev")==rv and good[rv][3] else None,"natural_failure":failed,"eligible_recovery":eligible,"same_response_recovery":recovered,"reviews":[(a["id"],a["revision"]) for a in reviews],"response_review_id":answer.get("review_id"),"basis_ui":ui.get("basis_messages",[]),"ui":ui,"evidence":str(folder)})
 return result
if __name__=="__main__":
 out=Path(sys.argv[2]);rows=audit(Path(sys.argv[1]));out.write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf8")
 print(len(rows),Counter((r["candidate"],r["http"]) for r in rows))
