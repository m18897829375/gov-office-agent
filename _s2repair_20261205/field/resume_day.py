"""Manually resume tomorrow only, after independent ownership and idle checks are active."""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime,timedelta,timezone
from pathlib import Path
from design import HERE,save

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--end',required=True,help='Explicit end with +08:00 on the actual continuation day')
    a=ap.parse_args()
    now=datetime.now(timezone(timedelta(hours=8)))
    end=datetime.fromisoformat(a.end)
    if end.date()!=now.date() or end.utcoffset()!=timedelta(hours=8) or end.date().isoformat()<='2026-12-05' or end-now<timedelta(minutes=12):
        raise ValueError('Manual next-day restart needs a current-day explicit deadline')
    from runner import read
    from drive_live import holds
    for path in (HERE/'deployment').glob('attempt-*/owner.json'):
        if holds(read(path)):raise RuntimeError('A campaign already owns this experiment')
    # Only archive prefilled pages for which even a launch timestamp was never written.
    root=HERE/'live-results'
    archive=HERE/'deployment'/('unsubmitted-'+str(time.time_ns()))
    for cell in root.iterdir():
        if not cell.is_dir():continue
        for wave in cell.iterdir():
            if not wave.is_dir() or (wave/'end.json').exists():continue
            if (wave/'launch.json').exists() or any(wave.rglob('timeline.jsonl')):
                raise RuntimeError('Unfinished launched wave requires evidence reconciliation: '+str(wave))
            dest=archive/cell.name/wave.name
            dest.parent.mkdir(parents=True,exist_ok=True)
            wave.rename(dest)
    env=dict(os.environ,S2_FIELD_DAY_END=a.end)
    run=HERE/'deployment'/('resume-'+str(time.time_ns()))
    run.mkdir()
    save(run/'request.json',dict(at=now.isoformat(),end=a.end))
    with (run/'guard.log').open('xb') as out:
        subprocess.Popen([sys.executable,'-u','night_guard.py'],cwd=HERE,env=env,stdout=out,stderr=out,creationflags=subprocess.CREATE_NO_WINDOW)
    return subprocess.call([sys.executable,'-u','drive_live.py'],cwd=HERE,env=env)
if __name__=='__main__':sys.exit(main())
