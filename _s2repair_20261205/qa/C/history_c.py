"""Replay archival receipt shapes in a separate SQLite backup with frozen C; never writes the archive."""
import hashlib,json,shutil,sqlite3,sys,tempfile
from pathlib import Path
from types import SimpleNamespace
q=Path(__file__).resolve().parent;area=q.parents[1];repo=area.parent;code=area/"C/harness-v1"
sys.path[:0]=[str(code),str(code/"src"),str(code/"tests")]
from scenarios.dsh_generator import complete_tool_results,revision_receipts
from scenarios.service import ScenarioService
from review.service import ReviewService
from gov_harness.cli import build_runtime
from scenarios.artifacts import SCENARIO_POLICY
from gov_harness.models import SystemClock,Subject,Clearance
def read(p):return json.loads(p.read_text(encoding="utf8"))
def main():
 rows=[];runner=repo/"_s2perf_20261204/runner";cell="iso-peak-pair-a-fixed-12-100-n20"
 hist=repo/"验收/results/notice-20261204-first-r1-astra03"
 cases=[]
 for folder in ["00-ab1-01","14-ab1-15"]:
  loc=runner/"cells"/cell/folder;rec=read(loc/"recovered.json")
  cases.append((folder,runner/"isolated"/cell/"runtime",rec["task_id"],Path(rec["meta"]).parent.name,read(loc/"result.json")["http"]))
 cases.append(("C-10",hist/"runtime","task-0006","S2-initial-06",read(hist/"cases/blind-10/first-client-meta.json")["http"]))
 for key,runtime,tid,label,http in cases:
  source=runtime/"dsh"/label;meta=read(source/"meta.json");native=source/"session.v4.jsonl";events=[json.loads(l) for l in (source/"events.jsonl").read_text(encoding="utf8").splitlines() if l]
  header=json.loads(native.open(encoding="utf8").readline());assert header["id"]==meta["session_id"]
  calls=complete_tool_results(events,native);receipts=revision_receipts(calls,tid,unique_authorship=True)
  assert http==502 and "creation_operation_id" not in meta
  with tempfile.TemporaryDirectory(dir=q,ignore_cleanup_errors=True) as temp:
   rtroot=Path(temp);dest=rtroot/"dsh"/label;dest.mkdir(parents=True)
   for name in ["meta.json","events.jsonl","session.v4.jsonl"]:shutil.copyfile(source/name,dest/name)
   with sqlite3.connect((runtime/"review.db").resolve().as_uri()+"?mode=ro",uri=True) as old,sqlite3.connect(rtroot/"review.db") as new:
    old.backup(new)
    v=old.execute("select revision,artifact_path,artifact_digest,dsh_session_id from revisions where task_id=? order by revision",(tid,)).fetchall()
    creator,tenant=old.execute("select created_by,tenant_id from review_tasks where id=?",(tid,)).fetchone()
    reviews=old.execute("select count(*) from reviews where task_id=?",(tid,)).fetchone()[0]
   for revision,path,digest,sid in v:
    target=rtroot/path;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(runtime/path,target)
    assert digest=="sha256:"+hashlib.sha256(target.read_bytes()).hexdigest()
   runtime_local=build_runtime(rtroot,clock=SystemClock(),policy_path=SCENARIO_POLICY)
   review=ReviewService.from_runtime(runtime_local);svc=SimpleNamespace(_review=review,_dsh_root=rtroot,_rt=runtime_local)
   actor=Subject(user_id=creator,tenant_id=tenant,roles=frozenset(["clerk"]),clearance=Clearance.PUBLIC)
   op="offline-test-prebound-"+key
   recover=lambda:ScenarioService.confirmed_interrupted_draft(svc,tid,actor,op)
   assert recover() is None
   (dest/"meta.json").write_text(json.dumps({**meta,"creation_operation_id":op},ensure_ascii=False),encoding="utf8")
   result=recover();last=v[-1]
   rows.append({"case":key,"original_http":http,"task":tid,"head":last[0],"review_count":reviews,"native_matches":True,"exit_code":meta["exit_code"],"original_head_session":last[3],"receipts":receipts,"head_digest":last[2],"unmodified_evidence_authorizes_new_request":False,"synthetic_prebinding_recovery":bool(result),"returned_revision":result["revision"] if result else None,"validation":result["validation"]["ok"] if result else None,"recovered_same_digest":result["artifact_digest"]==last[2] if result else None})
   review.close();del review, runtime_local,svc
 (q/"historical-receipts.json").write_text(json.dumps(rows,indent=2,ensure_ascii=False),encoding="utf8")
 print(json.dumps(rows,ensure_ascii=False))
if __name__=="__main__":main()
