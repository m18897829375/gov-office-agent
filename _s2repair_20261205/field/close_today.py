"""Compute an immutable final record for this host stratum without contacting the GPU."""
from collections import Counter,defaultdict
from contextlib import closing
from datetime import datetime
from pathlib import Path
import json
import sqlite3
from design import HERE,digest
from runner import read,save,frozen
from ledger import report,summarize
from day_status import DAY,ROOT

def journal(runtime):
    dbpath=(runtime/'state.db').resolve()
    file=runtime/'journal.ndjson'
    items=[json.loads(s) for s in file.read_text('utf8').splitlines() if s] if file.exists() else []
    actual=[tuple(j.get(k) for k in ('id','task_id','step','phase','digest')) for j in items]
    with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True)) as db:
        want=db.execute('select id,task_id,step,phase,payload_digest from journal order by id').fetchall()
    return dict(file_rows=len(actual),db_rows=len(want),position_mismatches=sum(a!=b for a,b in zip(actual,want))+abs(len(actual)-len(want)),
                duplicate_export_ids=len(actual)-len({x[0] for x in actual}))

def close():
    plan=read(DAY/'plan.json')
    cells={}
    wave_rows=[]
    ended=set()
    for w in plan['blocks']:
        cell=f"{w['group']}-{w['version']}-{w['load']}"
        path=ROOT/cell/w['id']
        if not (path/'end.json').is_file(): raise RuntimeError('Pending: '+w['id'])
        launch=read(path/'launch.json')
        end=read(path/'end.json')['at']
        rows=[json.loads(s) for s in (path/'pacer.jsonl').read_text('utf8').splitlines() if s]
        samples=[r['pacer'] for r in rows if 'pacer' in r and 'error' not in r['pacer']]
        info=dict(id=w['id'],purpose=w['purpose'],source_wave=w['source_wave'],version=w['version'],group=w['group'],load=w['load'],round=w['round'],wave=w['wave'],
                  planned=len(w['cases']),end=end,**launch,pacer_jobs=len(read(path/'pacer-window-jobs.json')),
                  pacer_max_inflight=max((s.get('in_flight',0) for s in samples),default=None),pacer_max_queue=max((s.get('queue_depth',0) for s in samples),default=None),
                  pacer_oldest_wait_s=max((s.get('oldest_wait_seconds',0) for s in samples),default=None),pacer_samples=len(samples),pacer_sample_errors=len(rows)-len(samples))
        wave_rows.append(info)
        if w['purpose']=='original':ended.add(w['source_wave'])
        if cell not in cells:
            bind=read(ROOT/cell/'binding.json')
            prepared=Path(bind['prepared'])/'prepared.json'
            if digest(prepared)!=bind['prepared_sha256']:raise ValueError('Prepared workbench drift')
            cells[cell]=dict(route=bind['route_identity'],runtime=read(prepared)['runtime'],audit=journal(Path(read(prepared)['runtime'])))
    yesterday=read(HERE/'daily/20261205-215257/continuation.json')
    allwaves={w['id'] for w in frozen()[0]}
    y=set(yesterday['completed_wave_ids'])
    if y&ended or y|ended!=allwaves:raise ValueError('Duplicate or missing official wave')
    out=DAY/'final'/datetime.now().strftime('%Y%m%d-%H%M%S')
    report(ROOT,out,plan=plan)
    ledger=read(out/'ledger.json')
    if len(ledger)!=850 or sum(r['submitted'] for r in ledger)!=850:raise ValueError('Submission reconciliation required')
    by_wave=defaultdict(list)
    for r in ledger:by_wave[(r['group'],r['version'],r['load'],r['round'],r['wave'])].append(r)
    for w in wave_rows:
        rs=by_wave[w['group'],w['version'],w['load'],w['round'],w['wave']]
        w['ready']=summarize(rs,'ready')
        w['editable']=summarize(rs,'editable')
        w['body']=summarize(rs,'body')
    save(out/'wave-evidence.json',wave_rows)
    save(out/'workbench-audits.json',cells)
    coverage=dict(official_wave_count=len(allwaves),official_submissions_prior=300,official_submissions_today=len([r for r in ledger if r['purpose']=='original']),
                  separate_route_calibration=10,separate_bridges=60,non_overlapping_wave_ids=True,material_manifest_sha256=plan['frozen_materials'],schedule_sha256=digest(DAY/'plan.json'),host='39924')
    save(out/'coverage.json',coverage)
    return out
if __name__=='__main__':print(close())
