import json,os,subprocess,sys,tempfile
from pathlib import Path
p=Path(__file__).resolve().parent
w=p.parents[1]/"qa/D/preflight-source/harness-v1"
sys.path[:0]=[str(w),str(w/"src")]
from api.store import ApiStore
db=Path(tempfile.mkdtemp(dir=p))/"crash.db"
store=ApiStore(db)
env={**os.environ,"PYTHONPATH":os.pathsep.join([str(w),str(w/"src")]),"PYTHONDONTWRITEBYTECODE":"1"}
code="""from api.store import ApiStore
import sys,time
s=ApiStore(sys.argv[1])
with s.creation_owner('scope','key') as owner:
 assert owner
 s.idempotency_put('scope','key','digest',None,{'phase':'running'})
 print('ready',flush=True)
 time.sleep(120)
"""
proc=subprocess.Popen([sys.executable,"-c",code,str(db)],stdout=subprocess.PIPE,text=True,env=env)
try:
 assert proc.stdout.readline().strip()=="ready"
 with store.creation_owner("scope","key") as owner:assert not owner
finally:
 proc.terminate();proc.wait(timeout=10)
with store.creation_owner("scope","key") as owner:
 assert owner and store.idempotency_get("scope","key")["resource_id"] is None
(p/"process-crash.json").write_text(json.dumps({"second_worker_blocked":True,"killed_worker_releases_os_lock":True,"request_survives":True}),encoding="utf8")
