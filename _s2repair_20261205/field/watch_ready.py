"""Read-only wait for the one DSH readiness notice or marker. No GPU/network access."""
import json
import os
from pathlib import Path
import subprocess
import time
from datetime import datetime, timezone
from uuid import uuid4
import psutil
from design import HERE,save
from local_ready import signal,current_roots

def now(): return datetime.now(timezone.utc).isoformat()
def inspect():
    markers=[]
    for root in current_roots():
        if root!=HERE.parents[1]:
            marker=root/'GPU-ENV-READY.md'
            if marker.is_file(): markers.append(marker)
            root=root/'tasks'
            if not root.is_dir(): continue
        found=subprocess.run(['rg','--files','--hidden','-g','GPU-ENV-READY.md','-g','!**/.git/**','-g','!**/node_modules/**'],
                             cwd=root,capture_output=True,check=False)
        if found.returncode not in (0,1): raise RuntimeError('local marker enumeration unavailable')
        markers.extend(root/Path(s) for s in found.stdout.decode('utf8').splitlines() if s.strip())
    db=Path(os.environ['LOCALAPPDATA'])/'Codex/DshEvents/status.sqlite'
    for marker in markers or [None]:
        state=signal(db,marker)
        if state['dsh_ready']:
            if marker and state['matching_marker']: state['marker']=str(marker)
            return state
    return state

def wait():
    folder=HERE/'watch'/uuid4().hex
    folder.mkdir(parents=True)
    identity=dict(pid=os.getpid(),process_created_s=psutil.Process().create_time(),started=now(),phase='local_notice_only')
    save(folder/'identity.json',identity)
    print(json.dumps(dict(**identity,folder=str(folder)),ensure_ascii=False),flush=True)
    prev=None
    with (folder/'changes.jsonl').open('x',encoding='utf8') as log:
        while True:
            try: current=inspect()
            except (OSError,RuntimeError) as exc: current=dict(dsh_ready=False,error=type(exc).__name__)
            if current!=prev:
                line=json.dumps(dict(at=now(),**current),ensure_ascii=False)
                log.write(line+'\n');log.flush()
                print(line,flush=True)
                prev=current
            if current['dsh_ready']: return
            time.sleep(15)
if __name__=='__main__': wait()
