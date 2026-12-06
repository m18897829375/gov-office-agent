"""Read captured artifacts only; no HTTP client or field-runner dependency."""
from collections import defaultdict
from datetime import datetime,timezone,timedelta
from functools import lru_cache
from pathlib import Path
import argparse,hashlib,json,math,sqlite3,sys
from contextlib import closing
area=Path(__file__).resolve().parents[2]
code=area/"C/harness-v1";sys.path[:0]=[str(code),str(code/"src")]
from scenarios.dsh_generator import complete_tool_results,revision_receipts
def load(path):return json.loads(path.read_text(encoding="utf8"))
def digest(data):return "sha256:"+hashlib.sha256(data).hexdigest()
@lru_cache(maxsize=None)
def receipts(runtime):
 result=defaultdict(set)
 for path in (runtime/"dsh").glob("*/meta.json"):
  try:
   meta=load(path);tid=meta["business_task_id"];sid=meta["session_id"];native=path.with_name("session.v4.jsonl")
   with native.open(encoding="utf8") as f:header=json.loads(f.readline())
   events=[json.loads(l) for l in path.with_name("events.jsonl").read_text(encoding="utf8").splitlines() if l]
   if not sid or header.get("id")!=sid or header.get("type")!="session" or not any(e.get("type")=="session" and e.get("sessionId")==sid for e in events):continue
   for r,(sha,replayed) in revision_receipts(complete_tool_results(events,native),tid,unique_authorship=True).items():
    if not replayed:result[(tid,r)].add((sha,sid))
  except (ValueError,KeyError,OSError,RuntimeError):continue
 return result
def audit(root, utc_offset_minutes=None):
 results=[]
 for f in sorted(root.rglob("timeline.jsonl")):
  events=[json.loads(l) for l in f.read_text(encoding="utf8").splitlines() if l]
  at=lambda k:next((e for e in events if e["kind"]==k),{})
  start=at("submit").get("ms");http=at("http"); row={"path":str(f.parent),"submitted_ms":start,"http":http.get("status")}
  results.append(row)
  binding=f.parents[2]/"binding.json"
  if start is None or not binding.is_file():continue
  if http:
   row["http_s"]=(http["ms"]-start)/1000
   response=http.get("response",{})
   if http.get("status") in (200,201) and response.get("content"):
    row["http_draft_s"]=row["http_s"]
  row["observer_error"]=at("failure").get("error")
  row["case_id"]=f.parent.name.split("-",1)[-1]
  row["ended"]=(f.parent/"end.json").is_file()
  engine_file=f.parent/"engine.json"
  if engine_file.is_file():
   engine=load(engine_file);row["genuine_dsh"]=engine.get("kind")=="dsh" and engine.get("mock") is False
  bench=Path(load(binding)["prepared"]);runtime=Path(load(bench/"prepared.json")["runtime"])
  tid=http.get("task_id")
  evidence_source="http" if tid else None
  if not tid and at("request").get("idempotency_key"):
   with closing(sqlite3.connect((runtime/"api.db").resolve().as_uri()+"?mode=ro",uri=True)) as db:
    items=db.execute("SELECT DISTINCT resource_id FROM api_idempotency WHERE key=? AND (scope='scenario_tasks' OR scope LIKE 'scenario_tasks:%')",(at("request")["idempotency_key"],)).fetchall()
    if len(items)==1 and items[0][0]:
     tid=items[0][0];evidence_source="request_idempotency"
  if not tid:
   import re
   msg=(http.get("response",{}).get("error") or {}).get("message","")
   match=re.search(r"(S2-[A-Za-z0-9_-]+)[\\/]meta\.json",msg)
   if match and (runtime/"dsh"/match[1]/"meta.json").is_file():
    tid=load(runtime/"dsh"/match[1]/"meta.json").get("business_task_id");evidence_source="http_failure_meta"
  row["task_id"]=tid
  row["task_binding"]=evidence_source
  if not tid:continue
  with closing(sqlite3.connect((runtime/"review.db").resolve().as_uri()+"?mode=ro",uri=True)) as db:
   db.row_factory=sqlite3.Row
   candidate=db.execute("SELECT input_json FROM review_tasks WHERE id=?",(tid,)).fetchone()
   if not candidate or json.loads(candidate[0]) != load(f.parent/"input.json"):continue
   revs={r["revision"]:dict(r) for r in db.execute("SELECT * FROM revisions WHERE task_id=?",(tid,))}
  valid={}
  for rev,r in revs.items():
   p=(runtime/r["artifact_path"]).resolve()
   if not p.is_relative_to(runtime.resolve()) or not p.is_file():continue
   sha=digest(p.read_bytes());sid=r["dsh_session_id"]
   if sha==r["content_digest"]==r["artifact_digest"] and sha==digest(r["content"].encode()) and receipts(runtime).get((tid,rev))=={(sha,sid)}:
    valid[rev]=sha
  row["evidenced_versions"]=sorted(valid)
  for rev in sorted(valid):
   r=revs[rev]
   if json.loads(r["validation_json"] or "{}").get("ok") is not True:continue
   ts=datetime.fromisoformat(r["created_at"].replace("Z","+00:00"))
   row["backend_created_at_raw"]=r["created_at"]
   if ts.tzinfo is None:
    offset=load(binding).get("db_utc_offset_s",utc_offset_minutes*60 if utc_offset_minutes is not None else None)
    if offset is None:break
    ts=ts.replace(tzinfo=timezone(timedelta(seconds=offset)))
   elapsed=ts.timestamp()-start/1000
   if elapsed>=0:row["backend_s"]=elapsed;row["backend_revision"]=rev
   break
  first=revs.get(1)
  row["r1_structurally_valid"]=bool(first and 1 in valid and json.loads(first["validation_json"] or "{}").get("ok"))
  for kind in ("body","editable","ready"):
   event=at(kind);rev=event.get("rev")
   if rev in valid and event.get("task_id")==tid and digest(event.get("body","").encode())==valid[rev] and event.get("session_id")==revs[rev]["dsh_session_id"]:
    if kind=="ready" and not json.loads(revs[rev]["validation_json"] or "{}").get("ok"):continue
    row[kind+"_s"]=(event["ms"]-start)/1000;row[kind+"_revision"]=rev
  row["first_screen_is_r1"]=row.get("body_revision")==1
 return results
if __name__=="__main__":
 p=argparse.ArgumentParser();p.add_argument("capture_root",type=Path);p.add_argument("output",type=Path);p.add_argument("--utc-offset-minutes",type=int,help="Only from verified local server time zone");args=p.parse_args()
 with args.output.open("x",encoding="utf8") as out:
  for r in audit(args.capture_root,args.utc_offset_minutes):out.write(json.dumps(r,ensure_ascii=False)+"\n")
