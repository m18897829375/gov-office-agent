"""Apply the sealed validator to two models' already-scored, same-input old waves."""
import json,re,sys,hashlib
from pathlib import Path
from collections import Counter
r=Path(__file__).resolve().parent
release=r.parents[1];study=release.parents[1]
h=release/'candidate/harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
def read(p):return json.loads(p.read_bytes())
def save(p,v):p.write_text(json.dumps(v,ensure_ascii=False,indent=2),'utf8')
def fingerprints(value):return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True).encode()).hexdigest()
def material(d):
    score=read(d/'custodian/score.json')
    packets={p['id']:p for p in read(d/'reviewer/packets.json')}
    return {(x['load'],x['case']):(x,packets[x['id']]) for x in score['rows']}
q=material(study/'evaluation/qwen/old-mixed')
f=material(study/'evaluation/old-record-mixed')
locks={x['id']:x for x in read(study/'review/qwen-old-locked.json')}
classes={
    '9a437d':'指派办理记录','ca44d5':'指派办理记录','968339':'指派办理记录','0eb31a':'指派办理记录','cae079':'指派办理记录',
    'e07adf':'指派统一归档','154143':'指派统一归档','26ef0d':'倒置报告责任','0c4780':'要求收文方确认',
    '20a847':'无据已办事实','b321fc':'无据已办事实','00d2c6':'目录缺条款且扩充核查','ebc015':'目录缺条款且扩充核查','e75509':'废止依据'}
rows=[]
for k,(x,p) in q.items():
    y,peer=f[k];assert p['input']==peer['input'] and x['verdict']==locks[x['id']]['verdict']
    verdict=locks[x['id']]
    draft=p['draft']
    assert hashlib.sha256(draft.encode()).hexdigest()==x['draft_sha256'].removeprefix('sha256:')
    v=validate(p['input'],draft,False)['validation']
    z=validate(peer['input'],peer['draft'],False)['validation']
    rows.append(dict(load=k[0],case=k[1],sufficient=x['sufficient'],input_sha256=fingerprints(p['input']),
        id=x['id'],qwen_revision=x['revision'],qwen_draft_sha256=x['draft_sha256'],verdict=x['verdict'],
        reason=verdict['reason'],category=classes.get(x['id'][:6],''),ready=x['ready'] is not None,
        validator=v['ok'],issues=v['issues'],flash_verdict=y['verdict'],flash_ready=y['ready'] is not None,
        flash_validator=z['ok'],flash_id=y['id'],flash_draft_sha256=y['draft_sha256']))
assert len(rows)==25 and all(x['category'] for x in rows if x['verdict']=='须改稿')
save(r/'old-rows.json',rows)
print('Qwen',Counter((x['load'],x['sufficient'],x['verdict'],x['ready'],x['validator']) for x in rows))
print('Flash',Counter((x['load'],x['sufficient'],x['flash_verdict'],x['flash_ready'],x['flash_validator']) for x in rows))
for x in rows:
    if x['verdict']=='须改稿' or x['verdict']=='可送审' and not x['ready']:
        print(x['load'],x['case'],x['category'],x['ready'],x['validator'],[e['field'] for e in x['issues']])
