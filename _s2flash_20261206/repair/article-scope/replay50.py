import json,sys,hashlib
from pathlib import Path
from collections import Counter
r=Path(__file__).resolve().parent
root=r.parents[1]
variant=sys.argv[1]
tree={'R1':r.parents[2]/'_s2advance_20261206/delivery/candidate','R2':r.parent/'v2/candidate','candidate':r/'candidate'}[variant]
h=tree/'harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
rows=[]
for load in [5,20]:
    d=root/f'evaluation/old-paired-{load}'
    labels={x['id']:x for x in json.loads((root/f'review/old{load}-locked.json').read_bytes())}
    keys={x['id']:x for x in json.loads((d/'custodian/key.json').read_bytes())}
    for packet in json.loads((d/'reviewer/packets.json').read_bytes()):
        id=packet['id']
        key=keys[id]
        label=labels[id]
        digest=hashlib.sha256(packet['draft'].encode()).hexdigest()
        assert key['draft_sha256'].removeprefix('sha256:')==digest
        v=validate(packet['input'],packet['draft'],False)['validation']
        rows.append(dict(id=id,case=key['case'],wave=key['label'],revision=key['revision'],sha256=digest,verdict=label['verdict'],reason=label['reason'],allowed=v['ok'],issues=v['issues']))
assert len(rows)==50
(r/(variant+'-50.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),'utf8')
print(variant,Counter((x['verdict'],x['allowed']) for x in rows))
