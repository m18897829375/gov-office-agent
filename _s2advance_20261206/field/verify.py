"""Read-only post-wave verification; each invocation loads that wave's candidate verifier."""
from pathlib import Path
import collections
import json
import math
import sqlite3
import sys
sys.dont_write_bytecode=True
FIELD=Path(__file__).resolve().parent
ROOT=FIELD.parents[1]
archive=ROOT/'_s2repair_20261205/field'
sys.path[:0]=[str(archive/'post-entry'),str(archive)]
from causal_review import analyze,read
from design import save

def records(p):
    return [json.loads(v) for v in p.read_text('utf8').splitlines() if v.strip()]

def stat(values):
    times=sorted(x for x in values if x is not None)
    def quant(n,q):
        k=math.ceil(n*q)
        return round(times[k-1],3) if 0<k<=len(times) else None
    return dict(n=len(times),le180=sum(x<=180 for x in times),
        all_p50=quant(len(values),.5),all_p95=quant(len(values),.95),
        seen_p50=quant(len(times),.5),seen_p95=quant(len(times),.95))

def run(work):
    ids=read(work/'launch.json')['cases']; cases=work/'cases'
    rows=analyze(cases,ids)
    materials={c['id']:c for c in read(archive/'materials-v2.json')}
    rt=work/'runtime'
    db=sqlite3.connect((rt/'review.db').resolve().as_uri()+'?mode=ro',uri=True)
    for r in rows:
        folder=cases/r['case']
        tim=records(folder/'timeline.jsonl')
        clicks=[x for x in tim if x['kind']=='submit']
        assert len(clicks)==1
        r['clicked_ms']=clicks[0]['ms']
        for key in ['body','ready','editable']:
            e=next((v for v in tim if v['kind']==key and v['task_id']==r['task']),None)
            r['browser_'+key+'_s']=(e['ms']-r['clicked_ms'])/1000 if e else None
        r['sufficient']=materials[r['case']]['sufficient']
        r['stratum']=materials[r['case']]['stratum']
        for kind in ['http','body','editable','ready']:
            eligible=kind=='http' or (r['operation_bound'] and r['operation_matched_unique_head_receipt']
                      and r['dom_body_matches_head'] and (kind=='body' or r['dom_'+kind]))
            obs=next((x for x in tim if x['kind']==kind),None) if eligible else None
            r[kind+'_s']=(obs['ms']-r['clicked_ms'])/1000 if obs else None
        body=next((x for x in tim if x['kind']=='body'),{})
        r['first_revision']=body.get('rev') if r['body_s'] is not None else None
        r['observer_errors']=[x for x in tim if x['kind'] in ('dom_timeout','failure','http_capture_error')]
        r['reviews']=[dict(zip(('id','revision','action','state_after'),q)) for q in db.execute('select id,revision,action,state_after from reviews where task_id=?',(r['task'],))]
        r['distinct_content']=db.execute('select count(distinct content_digest) from revisions where task_id=?',(r['task'],)).fetchone()[0]
        for sess in r['session_evidence']:
            path=Path(sess['path']).parent
            ev=records(path/'events.jsonl')
            sess['profile']=read(path/'meta.json')['profile']
            sess['step_starts']=sum(e.get('phase')=='step_start' for e in ev)
            sess['turn_starts']=sum(e.get('phase')=='turn_start' for e in ev)
            sess['write_attempts']=sum(e['type']=='tool_call' and e['tool'].endswith(('biz_draft_write','biz_revision_revise')) for e in ev)
            sess['revision_rows']=len([q for q in r['written_revisions'] if q['session']==sess['session']])
            sess['final_reason']=next((e.get('reason',{}).get('kind') for e in reversed(ev) if e['type']=='final'),None)
        view=next((e for e in tim if e['kind']=='initial_body_viewport' and e['task_id']==r['task'] and e['rev']==r['first_revision']),{})
        r['initial_viewport']=view.get('viewport')
        r['initial_visible']=r['initial_viewport']['visible'] if r['initial_viewport'] and r['initial_viewport']['measured'] else None
        visual=next((e for e in tim if e['kind']=='visible_body' and e['task_id']==r['task'] and e['rev']==r['first_revision']),{})
        r['visible_s']=(visual['ms']-r['clicked_ms'])/1000 if visual else None
        r['timeline']=str(folder/'timeline.jsonl')
        r['issue_text']=(read(folder/'ui-evidence.json').get('head_validation') or {}).get('issues',[]) if (folder/'ui-evidence.json').exists() else None
    db.close()
    save(work/'verified-cases.json',rows)
    groups={}
    for group,selected in [('all',rows),('sufficient',[r for r in rows if r['sufficient']]),('insufficient',[r for r in rows if not r['sufficient']])]:
        groups[group]=dict(n=len(selected),http=collections.Counter(r['http_status'] for r in selected),
            initial_visible=sum(r['initial_visible'] is True for r in selected),
            initial_unknown_among_bodies=sum(r['body_s'] is not None and r['initial_visible'] is None for r in selected),
            r1=sum(r['first_revision']==1 for r in selected),
            **{key:stat([r[key+'_s'] for r in selected]) for key in ('body','editable','ready','visible','browser_body','browser_ready','browser_editable')},
            http_response=stat([r['http_s'] for r in selected]),
            bound=sum(r['operation_bound'] for r in selected),
            eligible_recovered=sum(r['eligible_shown'] for r in selected),zero_write_failures=sum(r['natural_failure_before_version'] for r in selected),
            first_viewport_basis=sum(r['label_in_initial_viewport'] is True for r in selected),
            reviews=sum(len(r['reviews']) for r in selected),
            write_attempts=sum(s['write_attempts'] for r in selected for s in r['session_evidence']),
            sessions=sum(len(r['session_evidence']) for r in selected),
            steps=sum(s['step_starts'] for r in selected for s in r['session_evidence']),
            directed_revisions=sum(r['directed_repair_sessions'] for r in selected),
            distinct_bodies=sum(r['distinct_content'] for r in selected))
    if (work/'postflight.json').exists():
        pre=read(work/'preflight.json');post=read(work/'postflight.json');jobs=read(work/'pacer-jobs.json')
        steps=sum(s['step_starts'] for r in rows for s in r['session_evidence'])
        released=[j for j in jobs if j.get('release_ts') and j['path'].endswith('/chat/completions')]
        delta=post['engine']['request_success_total']-pre['engine']['request_success_total']
        save(work/'route-reconciliation.json',dict(native_step_starts=steps,pacer_released=len(released),
            pacer_states=collections.Counter(j['status'] for j in jobs),engine_success_delta=delta,
            count_difference=len(released)-steps,
            per_request_identity='Pacer records have request IDs; the shared DSH trace exposes no guaranteed join with those IDs. Count gaps, retries, cancellations and other traffic cannot be individually assigned.'))
    save(work/'summary.json',groups)
    print(json.dumps({k:[v['n'],v['body']['n'],v['ready']['n']] for k,v in groups.items()}))
if __name__=='__main__':
    run(Path(sys.argv[1]).resolve())
