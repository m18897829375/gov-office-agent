"""Verify one live candidate with its own sealed receipt parser and read-only stores."""
import argparse
import hashlib
import inspect
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from operation_check import audit,read
sys.dont_write_bytecode=True

def hash_data(data): return 'sha256:'+hashlib.sha256(data).hexdigest()
def rows(dbname,sql,params):
    with closing(sqlite3.connect(dbname.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        db.row_factory=sqlite3.Row
        return [dict(x) for x in db.execute(sql,params)]
def analyze(work,case_ids):
    prep=read(Path(read(work/'binding.json')['prepared'])/'prepared.json')
    repo=Path(prep['repo'])
    sys.path[:0]=[str(repo),str(repo/'src')]
    from review.service import ReviewService
    runtime=Path(prep['runtime']);results=[]
    for key in case_ids:
        case=work/key
        op=audit(case,runtime)
        events=[json.loads(line) for line in (case/'timeline.jsonl').read_text('utf8').splitlines()]
        http=next((e for e in events if e['kind']=='http'),{})
        response=http.get('response',{})
        detail=read(case/'detail.json') if (case/'detail.json').exists() else {}
        ui=read(case/'ui-evidence.json') if (case/'ui-evidence.json').exists() else {}
        task=op.get('task');opid=op.get('operation_id')
        db=runtime/'review.db'
        revs=rows(db,'select * from revisions where task_id=? order by revision',(task,))
        task_rows=rows(db,'select id,created_by,tenant_id,current_revision,state from review_tasks where id=?',(task,))
        head=revs[-1] if revs else {}
        native=[]
        for s in op.get('related_sessions',[]):
            meta=read(Path(s['path']))
            native.append({**s,**{k:meta.get(k) for k in ('exit_code','timed_out','launch_error','elapsed_s','repair_parent_digest')}})
        kwargs={'operation_id':opid}
        if opid and 'repair_parent_digest' in inspect.signature(ReviewService.dsh_write_evidence).parameters and head.get('revision')==2 and len(revs)==2:
            claims=rows(runtime/'api.db','select body_digest from api_idempotency where scope=? and key=?',('s2-directed-revision',task))
            if claims and claims[0]['body_digest']==revs[0]['content_digest'] and revs[0].get('dsh_session_id'):
                kwargs['repair_parent_digest']=claims[0]['body_digest']
        receipts=ReviewService.dsh_write_evidence(task,runtime,**kwargs) if opid else {}
        authors=receipts.get(head.get('revision'),set())
        dig=head.get('content_digest')
        artefact=(runtime/(head.get('artifact_path') or '')).resolve()
        bytes_ok=bool(dig and artefact.is_relative_to(runtime.resolve()) and artefact.is_file()
                     and hash_data(artefact.read_bytes())==dig==head.get('artifact_digest')==hash_data(head['content'].encode('utf8')))
        unique=bool(len(authors)==1 and any(d==dig and head.get('dsh_session_id') in (sid,None) for d,sid in authors))
        code=(response.get('generation_error') or response.get('error') or {}).get('code')
        failed_before=bool(code and not revs)
        interrupted=response.get('generation_status')=='interrupted'
        registration=rows(runtime/'api.db','select scope from api_idempotency where key=? and resource_id=?',(next(e['idempotency_key'] for e in events if e['kind']=='request'),task))
        from operation_check import hash_json
        scope_matches=bool(len(task_rows)==1 and len(registration)==1 and registration[0]['scope']=='scenario_tasks:'+hash_json([task_rows[0]['tenant_id'],task_rows[0]['created_by']]))
        elig=bool(code in ('tool_timeout','upstream_unavailable','state_conflict') and op['operation_bound'] and scope_matches and head and bytes_ok and unique)
        body_ev=next((e for e in events if e['kind']=='body'),{})
        shown=bool(body_ev and body_ev.get('task_id')==task and body_ev.get('rev')==head.get('revision') and body_ev.get('body')==head.get('content') and bytes_ok)
        notes=ui.get('basis_messages',[])
        results.append(dict(case=key,candidate=prep['version'],task=task,http_status=http.get('status'),response_generation_status=response.get('generation_status'),generation_error_code=code,
                response_phase=op['registration_phase'],operation_bound=op['operation_bound'],matched_actor_scope=scope_matches,session_evidence=native,
                revision_count=len(revs),written_revisions=[dict(rev=r['revision'],parent=r['parent_revision'],source=r['source'],session=r['dsh_session_id'],validation=json.loads(r['validation_json'] or '{}')) for r in revs],
                directed_repair_sessions=sum(s['stage']=='revise' and s['operation_matches'] for s in native),natural_interruption=interrupted,natural_failure_before_version=failed_before,
                eligible_write_then_failure=elig,eligible_shown=elig and shown,operation_matched_unique_head_receipt=unique,disk_matches_db=bytes_ok,
                dom_body_matches_head=shown,dom_editable=shown and any(e['kind']=='editable' for e in events),dom_ready=shown and any(e['kind']=='ready' for e in events),
                terminal_state=task_rows[0]['state'] if task_rows else None,same_revision_pending=bool(ui.get('pending_review') and ui['pending_review']['revision']==head.get('revision')),
                ui_snapshot_available=bool(ui),label_in_dom=any(m.get('matched')=='依据待补' for m in notes) if ui else None,
                label_in_initial_viewport=any(m.get('matched')=='依据待补' and m.get('unobscured_in_viewport') for m in notes) if ui else None,
                issue_codes=[(v.get('field'),v.get('code')) for v in json.loads(head.get('validation_json') or '{}').get('issues',[])],
                submit_button=ui.get('submit_button'),native_revision_evidence={k:sorted(v) for k,v in receipts.items()},ui_proof=str(case/'ui-evidence.json') if ui else None))
    return results
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('work',type=Path)
    ap.add_argument('--plan',required=True,type=Path)
    a=ap.parse_args()
    result=analyze(a.work,read(a.plan)['case_ids'])
    with (a.work/'causal-review.json').open('x',encoding='utf8') as f:json.dump(result,f,ensure_ascii=False,indent=2)
    for r in result:
        print(r['case'],r['http_status'],r['response_generation_status'],r['operation_bound'],r['revision_count'],r['eligible_write_then_failure'],r['dom_ready'],r['label_in_dom'],r['label_in_initial_viewport'])
