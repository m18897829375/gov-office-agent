import json,hashlib,sys
from collections import Counter
from pathlib import Path
r=Path(__file__).resolve().parent
root=r.parents[1]
version=sys.argv[1]
h=(r/'candidate' if version=='candidate' else r.parent/'release04/candidate')/'harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
d=root/'evaluation/old-verified-mixed'
labels={x['id']:x for x in json.loads((root/'review/verified04-locked.json').read_bytes())}
keys={x['id']:x for x in json.loads((d/'custodian/key.json').read_bytes())}
rows=[]
for p in json.loads((d/'reviewer/packets.json').read_bytes()):
    k=keys[p['id']]
    assert k['draft_sha256'].removeprefix('sha256:')==hashlib.sha256(p['draft'].encode()).hexdigest()
    v=validate(p['input'],p['draft'],False)['validation']
    rows.append(dict(**labels[p['id']],case=k['case'],wave=k['label'],revision=k['revision'],digest=k['draft_sha256'],allowed=v['ok'],issues=v['issues']))
assert len(rows)==25
(r/(version+'-old-verified25.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),'utf8')
print(version,Counter((x['verdict'],x['allowed']) for x in rows))
print([x for x in rows if x['id'].startswith('931d78d41')])




