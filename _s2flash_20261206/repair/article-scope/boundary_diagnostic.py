import json,sys,hashlib
from copy import deepcopy
from pathlib import Path
r=Path(__file__).resolve().parent
h=r/'candidate/harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
root=r.parents[1]/'runtime/runs/old-release20'
rows=json.loads((root/'verified-cases.json').read_bytes())
unready=[row for row in rows if row['sufficient'] and not row['dom_ready']]
assert len(unready)==1
x=unready[0]
task=json.loads((root/'cases'/x['case']/'detail.json').read_bytes())['task']
draft=task['head']['content']
data=task['input']
actor=data['elements']['main_recipient']
deadline=data['elements']['deadline']
cite=data['elements']['basis'][0]
orig=f'按照{cite}，{actor}于{deadline}将登记结果交资料岗'
assert orig in draft
handoff='将登记结果交资料岗'
variants=[
    ('真实稿，期限只有事项说明载明',draft,data),
    ('分开归属并保留原期限',draft.replace(orig,f'按照{cite}，请{handoff}。本次办理期限为{deadline}'),data),
    ('无直接引文归属，仍写同一主体与真实期限',draft.replace(orig,f'{actor}于{deadline}{handoff}'),data),
    ('直接引文中期限也由条款逐字载明',draft,deepcopy(data))]
variants[-1][2]['references'][0]['text']=data['references'][0]['text'].replace('并将登记结果交资料岗',f'并于{deadline}{handoff}')
out=[]
for label,text,d in variants:
    v=validate(d,text,False)['validation']
    out.append(dict(label=label,ok=v['ok'],issues=v['issues'],draft_sha256=hashlib.sha256(text.encode()).hexdigest()))
(r/'sealed-old-release-diagnostic.json').write_text(json.dumps(dict(selected_revision=x['first_revision'],rows=out),ensure_ascii=False,indent=2),'utf8')
print([(z['label'],z['ok']) for z in out])
