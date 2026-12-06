"""Verify causal joins, both audit chains, ordered journal and paired UI evidence."""
from collections import Counter
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys

from run import HERE, read, save, source
from replay_provider import fingerprint

def lines(p):
    return [json.loads(s) for s in p.read_text('utf8').splitlines() if s.strip()]

def query(path,sql,params=()):
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        return db.execute(sql,params).fetchall()

def verify(folder, provider):
    runtime=folder/'runtime'
    sys.path[:0]=[str(folder/'work/harness-v1/src'),str(folder/'work/harness-v1')]
    from gov_harness.models import audit_hash
    audit={}
    for filename in ('audit.jsonl','review_audit.jsonl'):
        rows=lines(runtime/filename)
        prev=''
        for i,item in enumerate(rows,1):
            raw={k:v for k,v in item.items() if k!='hash'}
            assert raw['prev_hash']==prev and raw['seq']==i and item['hash']==audit_hash(prev,raw),(filename,i)
            prev=item['hash']
        audit[filename]={'rows':len(rows),'last_hash':prev}
    persisted=query(runtime/'state.db','select line from journal_event order by id')
    projected=(runtime/'journal.ndjson').read_text('utf8').splitlines()
    assert [r[0].rstrip('\n') for r in persisted]==projected
    audit['journal_equal_rows']=len(persisted)
    cases={}
    links=lines(runtime/'mcp-links.ndjson')
    rev_events=lines(runtime/'review_audit.jsonl')
    for item in read(folder/'causal-review.json'):
        key=item['case']
        tid=item['task']
        path=folder/key
        src=read(path/'source.json')
        assert fingerprint(Path(src['path']))==src['sha256']
        logs=[l for l in provider if l['task']==tid and l['session_binding'] in {read(Path(s['path']))['_dsh']['session_id'] for s in item['session_evidence']}]
        attempts=sum(1 for r in logs for tool in r['tools'] if tool.rsplit('__',1)[-1] in ('biz_draft_write','biz_revision_revise'))
        db_rows=query(runtime/'review.db','select revision,content_digest,dsh_session_id from revisions where task_id=? order by revision',(tid,))
        ui=read(path/'ui-evidence.json')
        events=[e['kind'] for e in rev_events if e['task_id']==tid]
        write_links=[l for l in links if l['tool'] in ('biz.draft.write','biz.revision.revise') and l['dsh_session_id'] in {r['session_binding'] for r in logs}]
        assert item['operation_bound'] and item['matched_actor_scope']
        if db_rows:
            assert item['operation_matched_unique_head_receipt'] and item['disk_matches_db'] and item['dom_body_matches_head'],key
            assert all(sid for _,_,sid in db_rows)
        assert events.count('revision.created')==len(db_rows)
        terminal=read(path/'response.json')
        result=dict(http=terminal['status'],generation_status=terminal['body'].get('generation_status'),task=tid,
                    provider_write_intents=attempts,write_attempts=len(write_links),write_http=Counter(str(l['http_status']) for l in write_links),
                    versions=len(db_rows),distinct_bodies=len({r[1] for r in db_rows}),
                    recorded_model_steps=sum(r['recorded_step'] for r in logs),provider_overflow_steps=sum(not r['recorded_step'] for r in logs),
                    native_sessions=[dict(id=s['session'],stage=s['stage'],exit=s['exit_code']) for s in item['session_evidence']],
                    directed_repairs=item['directed_repair_sessions'],operation_bound=item['operation_bound'],matched_actor_scope=item['matched_actor_scope'],
                    unique_receipt=item['operation_matched_unique_head_receipt'],disk_verified=item['disk_matches_db'],browser_body=item['dom_body_matches_head'],
                    viewport=ui['viewport'],first_screen_basis=any(m['unobscured_in_viewport'] for m in ui['basis_messages']),
                    review_events=dict(Counter(events)),issues=item['issue_codes'])
        if (path/'gates.json').exists():
            g=read(path/'gates.json')
            result.update(editable=g['editor_roundtrip'],direct_gate=g['direct'][0],gateway_gate=g['gateway'][0],state=g['state'],pending=g['pending'])
            assert result['editable'] and result['direct_gate']==result['gateway_gate']==409 and not result['pending']
            assert 'review.submitted' not in events and 'review.decided' not in events
        if key=='field-13':
            assert result['http']==502 and not db_rows and len(write_links)==0 and attempts==1
        if key=='field-34':
            assert result['http']==201 and result['generation_status']=='interrupted' and db_rows
        if key=='repeat-34':
            assert attempts==24 and len(db_rows)==2 and result['distinct_bodies']==2 and result['write_http']['409']==22
        if key=='positive-13':
            g=read(path/'human-review.json')
            result['human_review']={k:v[0] for k,v in g.items()}
            assert events.index('review.submitted')<events.index('review.decided')<events.index('task.finalized')
        cases[key]=result
    return {'audit':audit,'cases':cases}

if __name__=='__main__':
    root=HERE/'runs'/sys.argv[1]
    evidence={name:verify(root/name,lines(root/'provider.jsonl')) for name in ('baseline','candidate')}
    for k in ('diag-02','diag-06'):
        assert not evidence['baseline']['cases'][k]['first_screen_basis'] and evidence['candidate']['cases'][k]['first_screen_basis']
    for key,base in evidence['baseline']['cases'].items():
        candidate=evidence['candidate']['cases'][key]
        for field in ('http','generation_status','write_attempts','write_http','versions','distinct_bodies','directed_repairs','browser_body','issues'):
            assert base[field]==candidate[field],(key,field)
    save(root/'verified.json',evidence)
    print(root/'verified.json')
