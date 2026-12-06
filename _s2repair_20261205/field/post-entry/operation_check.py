"""Read-only causal binding audit for an explicitly approved post-matrix S2 request."""
import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

def read(p):return json.loads(p.read_text('utf8'))
def hash_json(o):
    return 'sha256:'+hashlib.sha256(json.dumps(o,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode('utf8')).hexdigest()
def audit(case,runtime):
    ev=[json.loads(s) for s in (case/'timeline.jsonl').read_text('utf8').splitlines()]
    req=[e for e in ev if e['kind']=='request']
    if len(req)!=1:return dict(case=case.name,requests=len(req),operation_bound=False)
    key=req[0]['idempotency_key']
    with closing(sqlite3.connect((runtime/'api.db').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        rows=db.execute("select scope,resource_id,response_json,body_digest from api_idempotency where key=? and scope like 'scenario_tasks:%'",(key,)).fetchall()
    result=dict(case=case.name,registrations=len(rows),operation_bound=False)
    if len(rows)!=1:return result
    scope,tid,response,body_digest=rows[0]
    operation=hash_json([scope,key])
    body=dict(input=read(case/'input.json'),scenario='S2',submit=True,assemble=True)
    detail=read(case/'detail.json') if (case/'detail.json').exists() else None
    user_scope=None
    if detail:
        me=detail['me']
        user_scope='scenario_tasks:'+hash_json([me['tenant_id'],me['user_id']])
    linked=[]
    for f in (runtime/'dsh').glob('*/meta.json'):
        meta=read(f)
        if meta.get('business_task_id')!=tid and meta.get('creation_operation_id')!=operation:continue
        native=f.parent/'session.v4.jsonl'
        header={}
        if native.is_file():
            with native.open(encoding='utf8') as h:
                try: header=json.loads(next(h,''))
                except ValueError:pass
        linked.append(dict(path=str(f),stage=meta.get('stage'),revision=meta.get('target_revision'),
                           task_matches=bool(tid and meta.get('business_task_id')==tid),
                           operation_matches=meta.get('creation_operation_id')==operation,
                           session=meta.get('session_id'),native_session_matches=bool(meta.get('session_id') and header.get('id')==meta.get('session_id') and header.get('type')=='session')))
    response=json.loads(response)
    initial=[x for x in linked if x['stage']=='initial' and x['revision']==1]
    digest_ok=body_digest==hash_json(body)
    result.update(task=tid,registration_phase=response.get('phase'),body_digest_matches=digest_ok,actor_scope_matches=scope==user_scope if user_scope else None,
                  operation_id=operation,related_sessions=linked,operation_bound=bool(len(initial)==1 and digest_ok and
                    initial[0]['task_matches'] and initial[0]['operation_matches'] and initial[0]['native_session_matches'] and (not user_scope or scope==user_scope)))
    return result
if __name__=='__main__':
    a=argparse.ArgumentParser()
    a.add_argument('case',type=Path)
    a.add_argument('runtime',type=Path)
    v=a.parse_args()
    print(json.dumps(audit(v.case,v.runtime),ensure_ascii=False,indent=2))
