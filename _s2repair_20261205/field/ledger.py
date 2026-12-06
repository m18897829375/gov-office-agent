"""Offline reconciliation, paired denominators, blind review package."""
import argparse
import hashlib
import json
import math
import sqlite3
import sys
from contextlib import closing
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from runner import HERE, frozen, read, save

def ms(stamp,offset=None):
    value=datetime.fromisoformat(stamp.replace('Z','+00:00'))
    if not value.tzinfo:
        if offset is None: raise ValueError('Database clock lacks recorded local offset')
        value=value.replace(tzinfo=timezone(timedelta(seconds=offset)))
    return value.timestamp()*1000

def rank(values,p):
    if not values: return None
    item=sorted(x if x is not None else math.inf for x in values)[math.ceil(len(values)*p)-1]
    return None if math.isinf(item) else item

def summarize(rows,key):
    vals=[r[key] for r in rows]
    good=[x for x in vals if x is not None]
    return dict(n=len(vals),observed=len(good),within180=sum(x<=180 for x in good),
                p50_all=rank(vals,.5),p95_all=rank(vals,.95),
                p50_observed=rank(good,.5),p95_observed=rank(good,.95))

def audit_record(runtime,tid,inp,start,end,offset=None):
    file=runtime/'review.db'
    if not file.is_file(): return None,[]
    with closing(sqlite3.connect(file.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        if not tid:
            possible=[r['id'] for r in db.execute('select id,input_json,created_at from review_tasks')
                      if json.loads(r['input_json'])==inp and start<=ms(r['created_at'],offset)<=end]
            if len(possible)!=1: return None,[]
            tid=possible[0]
        revs=[dict(r) for r in db.execute('select * from revisions where task_id=? order by revision',(tid,))]
    return tid,revs

def receipts_for_task(runtime,tid):
    # Frozen D helper parses local native-tool receipts, without creating a service or opening a connection.
    sys.dont_write_bytecode=True
    repo=HERE.parent/'D/harness-v1'
    for path in (repo,repo/'src'):
        if str(path) not in sys.path: sys.path.insert(0,str(path))
    from review.service import ReviewService
    return ReviewService.dsh_write_evidence(tid,runtime)

def verified_artifact(runtime,rev,receipts):
    body='sha256:'+hashlib.sha256(rev['content'].encode('utf8')).hexdigest()
    dest=(runtime/(rev.get('artifact_path') or '')).resolve()
    if not dest.is_relative_to(runtime.resolve()) or not dest.is_file(): return False
    return (body==rev.get('content_digest')==rev.get('artifact_digest')
            and body=='sha256:'+hashlib.sha256(dest.read_bytes()).hexdigest()
            and receipts.get(rev['revision'])=={(body,rev['dsh_session_id'])})

def report(root,out,receipt_reader=receipts_for_task,plan=None):
    blocks,materials=frozen()
    if plan is not None: blocks=plan['blocks']
    rows=[]
    packets=[]
    assignments=[]
    out.mkdir(parents=True,exist_ok=False)
    for w in blocks:
        group,ver,load=w['group'],w['version'],w['load']
        cell=root/f'{group}-{ver}-{load}'
        for i,c in enumerate(w['cases']):
            m=materials[c]
            folder=cell/w['id']/f'{i:02}-{c}'
            r=dict(group=group,version=ver,load=load,round=w['round'],wave=w['wave'],case=c,stratum=m['stratum'],
                   sufficient=m['sufficient'],doc_type=m['input']['doc_type'],subject=m['input']['elements']['subject'],
                   ref_chars=sum(len(ref['text']) for ref in m['input'].get('references',[])),
                   path=str(folder),submitted=False,editable=None,ready=None,http=None,backend=None,first_pass=None,
                   body=None,diagnosis='unrun')
            if plan is not None: r.update(host=plan['host'],run_date=plan['date'],source_wave=w['source_wave'],purpose=w['purpose'])
            rows.append(r)
            log=folder/'timeline.jsonl'
            if not log.exists(): continue
            events=[json.loads(x) for x in log.read_text('utf8').splitlines()]
            first={kind:next((e for e in events if e['kind']==kind),{}) for kind in ('submit','http','body','ready','editable','failure')}
            start=first['submit'].get('ms')
            if start is None:
                r['diagnosis']='input_or_click_failure'
                continue
            r['submitted']=True
            for k in ('http','ready','editable','body'):
                e=first[k]
                if e and (k!='http' or (200<=e['status']<300 and e.get('task_id'))):
                    r[k]=(e['ms']-start)/1000
            r['task_id']=first['http'].get('task_id') or first['body'].get('task_id')
            r['front_ready_with_insufficient_material']=r['ready'] is not None and not m['sufficient']
            r['http_status']=first['http'].get('status')
            r['http_failure']=first['http'].get('response',{}).get('error') if first['http'] else None
            r['browser_failure']=first['failure'].get('error')
            binding=read(cell/'binding.json')
            offset=binding.get('db_utc_offset_s')
            prepared=Path(binding['prepared'])
            runtime=Path(read(prepared/'prepared.json')['runtime'])
            end=max(e['ms'] for e in events)
            tid,revs=audit_record(runtime,r['task_id'],m['input'],start,end,offset)
            r['recovered_id']=tid
            r['revision_evidence']=[]
            receipts=receipt_reader(runtime,tid) if revs else {}
            verified={}
            for rev in revs:
                ok=json.loads(rev['validation_json'] or '{}').get('ok') is True
                integrity=verified_artifact(runtime,rev,receipts)
                valid=bool(rev['content'].strip() and rev['dsh_session_id'] and ok and integrity)
                if integrity: verified[rev['revision']]=rev
                output=json.loads(rev['output_json'] or '{}')
                r['revision_evidence'].append(dict(rev=rev['revision'],ok=ok,session=rev['dsh_session_id'],at=rev['created_at'],
                        validation=json.loads(rev['validation_json'] or '{}'),verified_artifact_and_session=integrity,
                        format_check=output.get('format_check'),basis_evidence=output.get('basis_evidence'),
                        basis_elements=[x for x in output.get('elements_table',[]) if isinstance(x,dict) and x.get('name')=='basis']))
                if r['first_pass'] is None: r['first_pass']=valid
                if valid and r['backend'] is None: r['backend']=(ms(rev['created_at'],offset)-start)/1000
            r['observed_dom']={key:r[key] for key in ('body','editable','ready')}
            for key in ('body','editable','ready'):
                obs=first[key]
                rev=verified.get(obs.get('rev'))
                if not (rev and obs.get('task_id')==tid and obs.get('body')==rev['content']
                        and (key!='ready' or json.loads(rev['validation_json'] or '{}').get('ok') is True)):
                    r[key]=None
            r['front_ready_with_insufficient_material']=r['ready'] is not None and not m['sufficient']
            r['diagnosis']=('http_or_browser_failure' if r['browser_failure'] or r['http_failure'] else
                            'no_linked_revision' if not revs else
                            'backend_ready_front_missing' if r['backend'] is not None and r['ready'] is None else
                            'editable_only' if r['editable'] is not None and r['ready'] is None else
                            'front_ready' if r['ready'] is not None else 'no_front_delivery')
            if first['body']:
                code=hashlib.sha256((w['id']+':'+str(i)).encode()).hexdigest()[:16]
                packets.append(dict(blind_id=code,input=m['input'],draft=first['body']['body'],basis_clause=None,
                                    subject_action_scope_deadline=None,unsupported_obligation=None,reviewer=None))
                assignments.append(dict(blind_id=code,path=str(folder)))
    cells=defaultdict(list)
    for r in rows: cells[(r['group'],r['version'],r['load'])].append(r)
    summary=[]
    for (g,v,l), rr in cells.items():
        submitted=[r for r in rr if r['submitted']]
        summary.append(dict(group=g,version=v,load=l,planned=len(rr),submitted=len(submitted),
                            sufficient_ready=summarize([r for r in submitted if r['sufficient']],'ready'),
                            first_pass=sum(r['first_pass'] is True for r in submitted),
                            false_ready=sum(r.get('front_ready_with_insufficient_material',False) for r in submitted),
                            **{k:summarize(submitted,k) for k in ('editable','ready','http','backend','body')}))
    save(out/'ledger.json',rows)
    save(out/'summary.json',summary)
    save(out/'blind.json',sorted(packets,key=lambda x:x['blind_id']))
    save(out/'blind-key.json',assignments)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('root',type=Path)
    ap.add_argument('out',type=Path)
    a=ap.parse_args()
    report(a.root,a.out)

