"""Close a stopped day's ledger locally; no GPU access."""
from collections import Counter,defaultdict
from datetime import datetime
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from runner import HERE,read,save,frozen
from ledger import report,summarize
from cutoff import ZONE,ADMIT_UNTIL

def close():
    root=HERE/'live-results'
    stamp=datetime.now(ZONE)
    out=HERE/'daily'/stamp.strftime('%Y%m%d-%H%M%S')
    report(root,out)
    rows=read(out/'ledger.json')
    blocks,_=frozen()
    cell_rows=defaultdict(list)
    for r in rows:
        if r['submitted']:cell_rows[(r['group'],r['version'],r['load'],r['round'])].append(r)
    complete=[]
    remaining=[]
    evidence={}
    last=0
    for b in blocks:
        cell=root/f"{b['group']}-{b['version']}-{b['load']}"
        path=cell/b['id']
        if (path/'end.json').exists():complete.append(b['id'])
        else:remaining.append(b['id'])
        if not (path/'launch.json').is_file():continue
        if not (path/'end.json').exists():raise RuntimeError('Launched wave is still active; reconcile before closure')
        for f in path.glob('*/timeline.jsonl'):
            starts=[e['ms']/1000 for line in f.read_text('utf8').splitlines() if (e:=json.loads(line))['kind']=='submit']
            if starts: last=max(last,max(starts))
        if cell.name in evidence:continue
        rt=Path(read(Path(read(cell/'binding.json')['prepared'])/'prepared.json')['runtime'])
        file=[(j['id'],j['task_id'],j['step'],j['phase'],j['digest']) for line in (rt/'journal.ndjson').read_text('utf8').splitlines() if line and (j:=json.loads(line))]
        with closing(sqlite3.connect((rt/'state.db').as_uri()+'?mode=ro',uri=True)) as db:
            dbrows=db.execute('select id,task_id,step,phase,payload_digest from journal order by id').fetchall()
        evidence[cell.name]=dict(file_rows=len(file),db_rows=len(dbrows),mismatch_positions=sum(a!=d for a,d in zip(file,dbrows))+abs(len(file)-len(dbrows)))
    if last>ADMIT_UNTIL.timestamp(): raise ValueError('A click occurred beyond the admission cutoff')
    stats=[]
    for key,batch in cell_rows.items():
        stats.append(dict(group=key[0],version=key[1],load=key[2],round=key[3],
                          **{k:summarize(batch,k) for k in ('ready','editable','body','http','backend')}))
    save(out/'continuation.json',dict(last_submit=datetime.fromtimestamp(last,ZONE).isoformat(),completed_wave_ids=complete,remaining_wave_ids=remaining,next_wave=remaining[0] if remaining else None,
         counts=dict(Counter(r['group'] for r in rows if r['submitted'])),source_plan_sha256=(HERE/'manifest-v2.sha256').read_text('ascii'),blind_review='human not completed'))
    save(out/'journal-comparison.json',evidence)
    save(out/'rounds.json',stats)
    print(out,read(out/'continuation.json')['counts'],remaining[0] if remaining else None)
if __name__=='__main__':close()
