import json,sqlite3,sys,hashlib,re
from pathlib import Path
from contextlib import closing
from collections import Counter
here=Path(__file__).resolve().parent;sys.path.insert(0,str(here.parent))
from audit import complete_tool_results
read=lambda p:json.loads(p.read_text(encoding="utf8"))
day=here.parents[2]/"field/day-20261206-39924";cases=[]
for folder in sorted((day/"live-results").glob("main-*-5/*/*-field-34")):
 if not (folder/"end.json").exists():continue
 events=list(map(json.loads,(folder/"timeline.jsonl").read_text(encoding="utf8").splitlines()));clicked=next(v for v in events if v["kind"]=="request")
 http=next(v for v in events if v["kind"]=="http");res=http["response"]
 rt=Path(read(Path(read(folder.parents[1]/"binding.json")["prepared"])/"prepared.json")["runtime"])
 with closing(sqlite3.connect((rt/"api.db").as_uri()+"?mode=ro",uri=True)) as db:
  ids=db.execute("select distinct resource_id from api_idempotency where key=? and scope like 'scenario_tasks%'",(clicked["idempotency_key"],)).fetchall()
  tid=res.get("task_id") or (ids[0][0] if len(ids)==1 else None)
  if not tid:
   m=re.search(r"(S2-[\w-]+)[\\/]meta\.json",(res.get("error") or {}).get("message",""))
   if m:tid=read(rt/"dsh"/m[1]/"meta.json")["business_task_id"]
  claim=db.execute("select created_at,body_digest from api_idempotency where scope='s2-directed-revision' and key=?",(tid,)).fetchall()
 item={"cell":folder.parents[1].name,"http":http["status"],"path":str(folder),"task_id":tid,"click_key":clicked["idempotency_key"],"directed_claims":claim,"sessions":[]}
 with closing(sqlite3.connect((rt/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
  item["db_versions"]=[dict(revision=rev,created_at=ts,source=source,artifact_digest=digest,operation=op,dsh_session_id=sid) for rev,ts,source,digest,op,sid in db.execute("select revision,created_at,source,artifact_digest,request_id,dsh_session_id from revisions where task_id=? order by revision",(tid,))]
 for m in (rt/"dsh").glob("*/meta.json"):
  meta=read(m)
  if meta.get("business_task_id")!=tid:continue
  native=m.with_name("session.v4.jsonl"); ev=list(map(json.loads,m.with_name("events.jsonl").read_text(encoding="utf8").splitlines()));args={}; filtered=[]
  for row in map(json.loads,native.read_text(encoding="utf8").splitlines() if native.is_file() else []):
   d=row.get("data") or {}
   if row["type"]=="tool/call" and d.get("name","").endswith(("biz_draft_write","biz_revision_revise")):
    try:arg=json.loads(d["arguments"])
    except ValueError:continue
    args[d["callId"]]=arg
  for r in complete_tool_results(ev,native):
   x=r.get("payload")
   if not isinstance(x,dict) or not r.get("tool","").endswith(("biz_draft_write","biz_revision_revise")):continue
   arg=args.get(r["call_id"],{});link=arg.get("_dsh") or {}
   filtered.append({"call_id":r["call_id"],"tool":r["tool"],"requested_revision":arg.get("revision") or arg.get("new_revision"),"client_call_is_initial":link.get("call_id")==f"{tid}:r1","request_body_sha256":hashlib.sha256((arg.get("content") or "").encode()).hexdigest(),"resolved_key":x.get("idempotency_key"),"join_kind":x.get("join_kind"),"receipt_sha":(x.get("artifact") or {}).get("sha256"),"revision":x.get("revision"),"replay":x.get("replay"),"dedup_hit":x.get("dedup_hit"),"validation":x.get("validation"),"ok":x.get("ok")})
  item["sessions"].append({"folder":str(m.parent),"stage":meta.get("stage"),"session":meta.get("session_id"),"declared_call_id":(meta.get("_dsh") or {}).get("call_id"),"target_revision":meta.get("target_revision"),"exit":meta.get("exit_code"),"writes":filtered})
 cases.append(item)
(here/"field34-write-chain.json").write_text(json.dumps(cases,ensure_ascii=False,indent=2),encoding="utf8")
for r in cases:
 print(r["cell"],r["task_id"],len(r["db_versions"]),len(r["directed_claims"]),[(s["stage"],len(s["writes"]),Counter((v["join_kind"],v["client_call_is_initial"]) for v in s["writes"])) for s in r["sessions"]])
