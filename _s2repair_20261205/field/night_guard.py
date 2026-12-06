"""Independent Shanghai hard cutoff. Releases only verified descendants of our local launchers."""
import json
import time
import os
from datetime import datetime
from pathlib import Path
import psutil
from cutoff import ADMIT_UNTIL,HARD_STOP,ZONE
from design import HERE,save

def roots():
    dep=Path(os.environ.get('S2_FIELD_DEPLOYMENT',HERE/'deployment'))
    paths=[*dep.glob('*-launcher.json'),*dep.glob('attempt-*/owner.json')]
    found=[]
    for p in paths:
        identity=json.loads(p.read_text('utf8'))
        try:
            proc=psutil.Process(identity['pid'])
            if proc.create_time()!=identity['process_created_s']:continue
            own=Path(proc.cwd()).resolve()==HERE and any(str(x).endswith(('drive_live.py','live_workbench.py','today.py')) for x in proc.cmdline())
            if not own and 'verified_argv' in identity:
                own=proc.cmdline()==identity['verified_argv'] and Path(proc.cwd()).resolve()==Path(identity['verified_cwd']).resolve() and Path(proc.cwd()).resolve().is_relative_to(Path(os.environ.get('S2_FIELD_LIVE_ROOT',HERE.parent/'live')))
            if own:found.append(proc)
        except (psutil.NoSuchProcess,psutil.AccessDenied):pass
    return found
def release():
    owned=set()
    for p in roots():
        try: owned.update(p.children(recursive=True));owned.add(p)
        except psutil.NoSuchProcess: pass
    before=[dict(pid=p.pid,created=p.create_time()) for p in owned if p.is_running()]
    for p in owned:
        try:p.terminate()
        except psutil.NoSuchProcess:pass
    _,alive=psutil.wait_procs(owned,timeout=4)
    for p in alive:
        try:p.kill()
        except psutil.NoSuchProcess:pass
    _,remaining=psutil.wait_procs(alive,timeout=3)
    save(Path(os.environ.get('S2_FIELD_DEPLOYMENT',HERE/'deployment'))/('shutdown-'+str(time.time_ns())+'.json'),dict(at=datetime.now(ZONE).isoformat(),own_processes=before,remaining=[p.pid for p in remaining]))
def run():
    while datetime.now(ZONE)<HARD_STOP: time.sleep(min(30,max(.1,(HARD_STOP-datetime.now(ZONE)).total_seconds())))
    release()
if __name__=='__main__': run()
