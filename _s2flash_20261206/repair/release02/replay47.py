import json, sys, hashlib
from pathlib import Path
from collections import Counter
r=Path(__file__).resolve().parent
g=r.parents[2]/'_s2advance_20261206'
variant=sys.argv[1]
h=(r/'candidate' if variant in ('candidate','claims-only') else g/'delivery/candidate')/'harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
if variant in ('claims-only','handoff-only','v3'):
    import importlib.util
    handoff_root={'claims-only':g/'delivery/candidate','handoff-only':r/'candidate','v3':g/'grounding/post-field/candidate3'}[variant]
    name='scenarios.s2_handoff'
    spec=importlib.util.spec_from_file_location(name,handoff_root/'harness-v1/scenarios/s2_handoff.py')
    module=importlib.util.module_from_spec(spec)
    sys.modules[name]=module
    spec.loader.exec_module(module)
from test_notice_first_draft import validate
packets={p['id']:p for f in (g/'review').glob('live-*-blind/packets.json') for p in json.loads(f.read_bytes())}
rows=[]
for label in json.loads((r.parent/'frozen-labels-47.json').read_bytes()):
    p=packets[label['id']]
    digest=hashlib.sha256(p['draft'].encode()).hexdigest()
    assert digest==label['sha256']
    v=validate(p['material'],p['draft'],False)['validation']
    rows.append(dict(id=p['id'],decision=label['decision'],allowed=v['ok'],issues=v['issues'],sha256=digest))
(r/(variant+'-47.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),'utf8')
print(variant,Counter((x['decision'],x['allowed']) for x in rows))
if variant=='candidate':
    from scenarios.s2_claims import claim_issues
    for name,body,source,want in json.loads((r.parent/'frozen-cases.json').read_bytes()):
        data={'elements':{'basis':['《任务单》']},'references':[{'doc_id':'record','title':'任务单','text':source}]}
        assert (not claim_issues(body,data))==want,name
if variant=='candidate':
    legacy=json.loads((g/'grounding/post-field/candidate3-novel.json').read_bytes())
    checks=[]
    for item in legacy:
        v=validate(item['inputs'],item['body'])['validation']
        checks.append(dict(case=item['case'],expected=item['expected'],actual=v['ok'],issues=v['issues']))
    (r/'legacy-21.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),'utf8')
    assert all(x['expected']==x['actual'] for x in checks)



