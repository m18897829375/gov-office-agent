import sqlite3,sys,hashlib
from tempfile import TemporaryDirectory
from pathlib import Path
from observe import ROOT,read,save
code=ROOT/"frozen/harness-v1"
sys.path[:0]=[str(code),str(code/"src")]
from gov_harness.cli import build_runtime
from gov_harness.models import SystemClock
from review.service import ReviewService
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.dsh_generator import complete_tool_results, revision_receipts
task="task-0006"; runtime=ROOT/"runtime"; src=runtime/"review.db"
def row(conn):
 return conn.execute("select dsh_session_id,content_digest,artifact_digest from revisions where task_id=? and revision=1",(task,)).fetchone()
raw=(runtime/"artifacts"/task/"r0001/draft.md").read_bytes()
m=read(runtime/"dsh/S2-initial-06/meta.json")
import json
session_dir=runtime/"dsh/S2-initial-06"
ev=[json.loads(l) for l in (session_dir/"events.jsonl").read_text(encoding="utf8").splitlines() if l.strip()]
receipts=revision_receipts(complete_tool_results(ev,session_dir/"session.v4.jsonl"),task)
with sqlite3.connect(src.as_uri()+"?mode=ro",uri=True) as original, TemporaryDirectory() as tmp:
  root=Path(tmp)
  before=row(original)
  with sqlite3.connect(root/"review.db") as cloned:
      original.backup(cloned)
  cloned.close()
  rt=build_runtime(root,clock=SystemClock(),policy_path=SCENARIO_POLICY)
  svc=ReviewService.from_runtime(rt)
  changed=svc.recover_dsh_sessions(task,runtime)
  with sqlite3.connect(root/"review.db") as cloned:
      after=row(cloned)
  cloned.close()
  original_after=row(original)
  assert before==original_after and before[0] is None
  assert "sha256:"+hashlib.sha256(raw).hexdigest()==before[1]==before[2]
  if changed:
      assert after[0]==m["session_id"] and receipts[1]==(before[1],False)
  save(ROOT/"c10-isolated-recovery.json",{"task":task,"revision":1,"raw_initial_business_session":before[0],"original_unchanged":before==original_after,"database_digest":before[1],"artifact_digest":before[2],"confirmed_non_replay_write_receipt":receipts.get(1),"independent_meta_session":m["session_id"],"isolated_recovery_count":changed,"isolated_session_after":after[0],"business_state":"no first-client delivery; no approval record"})
  print(changed,after[0]==m["session_id"],receipts.get(1))

  del svc,rt
  import gc
  gc.collect()
