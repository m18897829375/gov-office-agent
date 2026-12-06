import hashlib,json
from pathlib import Path
r=Path(__file__).resolve().parent
d=r.parents[1]/'evaluation/old-handoff-mixed'
a={x['id']:x for x in json.loads((r/'baseline-old-handoff25.json').read_bytes())}
b={x['id']:x for x in json.loads((r/'candidate-old-handoff25.json').read_bytes())}
packets={p['id']:p for p in json.loads((d/'reviewer/packets.json').read_bytes())}
changes=[]
for k in a:
    assert a[k]['digest']==b[k]['digest']==hashlib.sha256(packets[k]['draft'].encode()).hexdigest()
    if a[k]['allowed']!=b[k]['allowed']:
        p=packets[k]
        changes.append(dict(id=k,digest=a[k]['digest'],revision=b[k]['revision'],case=b[k]['case'],before=a[k]['issues'],after=b[k]['issues'],source=p['input']['references'][0]['text']))
assert len(changes)==1 and changes[0]['case']=='diag-04'
counts={}
for f in ('candidate-47.json','candidate-50.json','candidate-old-final25.json','candidate-25.json','candidate-prompt25.json','candidate-syntax25.json','candidate-old-verified25.json'):
    x,y=[json.loads((root/f).read_bytes()) for root in (r.parent/'release05',r)]
    assert len(x)==len(y) and all(v['id']==w['id'] and v['allowed']==w['allowed'] for v,w in zip(x,y))
    counts[f]=len(x)
(r/'replay-check.json').write_text(json.dumps(dict(change=changes,unchanged_prior_groups=counts,total_prior=sum(counts.values())),ensure_ascii=False,indent=2),'utf8')
print(sum(counts.values()),'prior first drafts unchanged')
