import hashlib,json,sys,importlib.util
from pathlib import Path
from collections import Counter
r=Path(__file__).resolve().parent
project=r.parents[1]
version=sys.argv[1]
base=r.parent/'release04/candidate/harness-v1'
tree=r/'candidate/harness-v1'
h=base if version in ('baseline','handoff') else tree
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
if version in ('slots','handoff'):
    root=tree if version=='handoff' else base
    name='scenarios.s2_handoff'
    spec=importlib.util.spec_from_file_location(name,root/'scenarios/s2_handoff.py')
    module=importlib.util.module_from_spec(spec)
    sys.modules[name]=module
    spec.loader.exec_module(module)
from test_notice_first_draft import validate
d=project/'evaluation/old-syntax-mixed'
keys={x['id']:x for x in json.loads((d/'custodian/key.json').read_bytes())}
labels={x['id']:x for x in json.loads((project/'review/syntax-locked.json').read_bytes())}
rows=[]
for row in json.loads((d/'reviewer/packets.json').read_bytes()):
    id=row['id']
    digest=hashlib.sha256(row['draft'].encode()).hexdigest()
    assert digest==keys[id]['draft_sha256'].removeprefix('sha256:')
    v=validate(row['input'],row['draft'],False)['validation']
    rows.append(dict(**labels[id],case=keys[id]['case'],load=keys[id]['load'],revision=keys[id]['revision'],digest=digest,allowed=v['ok'],issues=v['issues']))
assert len(rows)==25
(r/(version+'-syntax25.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),'utf8')
folder=project/'runtime/runs/old-syntax20'
task=json.loads((folder/'cases/field-61/detail.json').read_bytes())['task']
c=[]
for p in sorted((folder/'runtime/artifacts/task-0018').glob('*/draft.md')):
    draft=p.read_text('utf8'); v=validate(task['input'],draft,False)['validation']
    c.append(dict(revision=p.parent.name,variant=version,digest=hashlib.sha256(draft.encode()).hexdigest(),allowed=v['ok'],issues=v['issues']))
(r/(version+'-field61-history.json')).write_text(json.dumps(c,ensure_ascii=False,indent=2),'utf8')
print(version,Counter((x['verdict'],x['allowed']) for x in rows),[x['allowed'] for x in c])

