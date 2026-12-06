import json,sqlite3,sys
from contextlib import closing
from pathlib import Path
from audit import load,digest,complete_tool_results
def trace(folder):
 key={r["id"]:r for r in load(folder/"key.json")};pack={r["id"]:r for r in load(folder/"packets.json")};traces=[]
 for decision in load(folder/"decisions.json"):
  case=key[decision["id"]]
  if case["version"]!="D" or not decision["verified_substantive_issue"]:continue
  f=Path(case["path"]);prep=Path(load(f.parents[1]/"binding.json")["prepared"]);runtime=Path(load(prep/"prepared.json")["runtime"]);topic=pack[decision["id"]]["input"]
  task=load(f/"detail.json")["task"]["id"]
  probe=decision["draft_quote"] or (topic["elements"]["deadline"] if decision["missing_exact_deadline"] else topic["elements"]["basis"][0])
  with closing(sqlite3.connect((runtime/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
   parts=db.execute("select revision,source,content,output_json,dsh_session_id,artifact_digest from revisions where task_id=? order by revision",(task,)).fetchall()
  writes={}
  for meta in (runtime/"dsh").glob("*/meta.json"):
   m=load(meta)
   if m.get("business_task_id")!=task:continue
   native=meta.with_name("session.v4.jsonl")
   if not native.is_file():continue
   events=[json.loads(l) for l in meta.with_name("events.jsonl").read_text(encoding="utf8").splitlines() if l];out=complete_tool_results(events,native)
   models={}
   for l in native.read_text(encoding="utf8").splitlines():
    event=json.loads(l);d=event.get("data") or {}
    if event.get("type")=="tool/call" and d.get("name","").endswith(("biz_draft_write","biz_revision_revise")):
     try:args=json.loads(d["arguments"])
     except (ValueError,TypeError):continue
     if isinstance(args,dict):models[d["callId"]]=args.get("content")
   for r in out:
    b=r.get("payload") or {}
    if r["call_id"] not in models or not isinstance(b,dict) or b.get("task_id")!=task or not b.get("ok") or b.get("replay") is not False or b.get("dedup_hit") is not False:continue
    writes[b["revision"]]={"session":m["session_id"],"stage":m["stage"],"call":r["call_id"],"tool":r["tool"],"input_text":models[r["call_id"]],"native_path":str(native),"receipt_digest":b["artifact"]["sha256"]}
  stages=[]
  for rev,src,body,out,sid,sha in parts:
   source=writes.get(rev)
   if source:assert source["receipt_digest"]==sha and source["session"]==sid
   stages.append({"revision":rev,"source":src,"native_write":source,"product_model_raw":json.loads(out).get("model_raw"),"assembled":body,"sha":sha,"probe_in_native":probe in source["input_text"] if source and source["input_text"] else None,"probe_in_model_raw":probe in (json.loads(out).get("model_raw") or ""),"probe_in_assembled":probe in body})
  screen=pack[decision["id"]]["first_screen_draft"]
  assert digest(screen.encode())==next(x["sha"] for x in stages if x["revision"]==case["rev"])
  traces.append({"case":case["case"],"probe":probe,"issue":decision["reason"] or "给定期限或依据缺失","input_source":decision["source_quote"],"stages":stages,"first_screen_revision":case["rev"],"first_screen":screen})
 (folder/"D-first-appearance.json").write_text(json.dumps(traces,ensure_ascii=False,indent=2),encoding="utf8")
 for r in traces:print(r["case"],r["first_screen_revision"],[(i["revision"],i["probe_in_native"],i["probe_in_assembled"]) for i in r["stages"]])
if __name__=="__main__":trace(Path(sys.argv[1]))
