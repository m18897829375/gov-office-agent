"""Summarize today's isolated stratum, retaining planned unsubmitted waves."""
from pathlib import Path
from collections import Counter
import json
import time
from design import HERE
from runner import read,save
from ledger import report
DAY=HERE/'day-20261206-39924'
ROOT=DAY/'live-results'
def main(full=False):
    from datetime import datetime
    plan=read(DAY/'plan.json')
    counts={}
    pending=[]
    for w in plan['blocks']:
        cell=ROOT/f"{w['group']}-{w['version']}-{w['load']}"
        wave=cell/w['id']
        if not (wave/'end.json').exists(): pending.append(w['id'])
        if not (wave/'launch.json').exists():continue
        box=counts.setdefault(w['purpose'],Counter())
        box['waves']+=1
        if (wave/'end.json').exists():box['ended']+=1
        for f in wave.glob('*/timeline.jsonl'):
            for ln in f.read_text('utf8').splitlines():
                try:box[json.loads(ln)['kind']]+=1
                except ValueError:pass
    print(json.dumps(dict(counts=counts,next_unfinished=pending[:1],remaining_waves=len(pending))))
    if full:
        out=DAY/'progress'/str(time.time_ns())
        report(ROOT,out,plan=plan)
        save(out/'progress.json',dict(counts=counts,remaining_waves=pending,host=plan['host'],date=plan['date']))
        print(out)
if __name__=='__main__':
    import sys
    main('--full' in sys.argv)
