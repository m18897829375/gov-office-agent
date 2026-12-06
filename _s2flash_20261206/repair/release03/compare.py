import hashlib,json
from pathlib import Path
r=Path(__file__).resolve().parent
d=r.parents[1]/'evaluation/old-final-mixed'
a={p['id']:p for p in json.loads((r/'baseline-old-final25.json').read_bytes())}
b={p['id']:p for p in json.loads((r/'candidate-old-final25.json').read_bytes())}
packets={p['id']:p for p in json.loads((d/'reviewer/packets.json').read_bytes())}
transition=[]
catalogue=[]
for key,old in a.items():
    new=b[key]
    assert old['digest']==new['digest']
    if old['allowed']!=new['allowed']:
        transition.append(dict(id=key,case=old['case'],wave=old['wave'],revision=old['revision'],digest=old['digest'],before=old['issues'],after=new['issues']))
    if new['verdict']=='须改稿' and new['case']=='diag-02':
        p=packets[key];e=p['input']['elements']
        catalogue.append(dict(id=key,sha256=old['digest'],deadline_in_elements=e['deadline'],actual_reference=p['input']['references'][0]['text'],asserted_source=[line for line in p['draft'].splitlines() if '本次记录载明' in line],issues_before=old['issues'],issues_after=new['issues'],allowed=new['allowed']))
assert len(transition)==3 and len(catalogue)==2
(r/'transitions.json').write_text(json.dumps(transition,ensure_ascii=False,indent=2),'utf8')
(r/'catalogue-evidence.json').write_text(json.dumps(catalogue,ensure_ascii=False,indent=2),'utf8')
for file in ['candidate-47.json','candidate-50.json','candidate-25.json','candidate-prompt25.json']:
    old=json.loads((r.parent/'release02'/file).read_bytes())
    new=json.loads((r/file).read_bytes())
    assert len(old)==len(new) and all(x['id']==y['id'] and x['allowed']==y['allowed'] for x,y in zip(old,new))
