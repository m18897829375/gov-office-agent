import json,pytest
from copy import deepcopy
from pathlib import Path
from test_business_mcp import brt,bclient,server,bearer,open_task
from test_notice_first_draft import validate
r=Path(__file__).resolve().parent
d=r.parents[1]/'evaluation/old-handoff-mixed'
keys={x['id']:x for x in json.loads((d/'custodian/key.json').read_bytes())}
p=next(x for x in json.loads((d/'reviewer/packets.json').read_bytes()) if keys[x['id']]['case']=='diag-04' and keys[x['id']]['load']==5)
waiver='本事项不要求每周报送进展情况，不设考核'
original='本次记录载明，'+waiver
assert original in p['draft']
cases=[
    ('原首屏','本次记录载明',waiver,'same',True),
    ('同指办理记录','此次办理记录记载',waiver,'same',True),
    ('原标准词','本次办理记录载明',waiver,'same',True),
    ('单独当前记录','本次记录显示',waiver,'separate',True),
    ('历史样稿','此次办理记录载明',waiver,'historical',False),
    ('未提供记录','本次记录载明',waiver,'missing',False),
    ('只有条文载明','本次记录载明',waiver,'article',False),
    ('错事项','本次记录载明',waiver,'wrong_subject',False),
    ('条件限定','本次记录载明',waiver,'scope',False),
    ('相反交办','此次办理记录载明',waiver,'conflict',False),
    ('改变频率','本次记录载明',waiver.replace('每周','每月'),'same',False),
    ('改变对象','本次记录载明',waiver.replace('进展情况','登记结果'),'same',False),
    ('新增免考核','本次记录载明',waiver,'no_assessment',False),
    ('错误归给条款','按照《东区资料室值班簿整理办法》第三条',waiver,'same',False)]
def packet(case):
    _,intro,claim,mode,want=case
    data=deepcopy(p['input'])
    ref=data['references'][0]
    if mode in ('separate','missing','article'):
        ref['text']=ref['text'].replace(waiver+'。','')
    if mode=='separate':data['references']=[ref,{'doc_id':'record','title':'本次办理记录','text':waiver+'。'}]
    if mode=='article':ref['text']=ref['text'].replace('本次办理记录。',waiver+'。\n本次办理记录。')
    if mode=='historical':ref['text']=ref['text'].replace('本次办理记录。','本次办理记录。历史办理记录，仅供参考。')
    if mode=='wrong_subject':ref['text']=ref['text'].replace('本次办理记录。','本次办理记录。事项：车辆核验。')
    if mode=='scope':ref['text']=ref['text'].replace(waiver,'仅限夜班，'+waiver)
    if mode=='conflict':ref['text']+='请每周报送进展情况。'
    if mode=='no_assessment':ref['text']=ref['text'].replace('，不设考核','')
    return data,p['draft'].replace(original,intro+'，'+claim)
@pytest.mark.parametrize('case',cases,ids=[x[0] for x in cases])
def test_full(case):
    v=validate(*packet(case),False)['validation']
    assert v['ok'] is case[-1],v
@pytest.mark.parametrize('route',['http','mcp'])
@pytest.mark.parametrize('case',cases,ids=[x[0] for x in cases])
def test_routes(bclient,server,case,route):
    data,body=packet(case);tid=open_task(bclient,input_data=data)
    w=server.biz_draft_write(task_id=tid,content=body)
    assert w['ok'] and w['validation']['ok'] is case[-1],w
    url='/v1/scenarios/tasks/'+tid
    if route=='http':status=bclient.post(url+'/submit',headers=bearer('clerk-key'),json={'expected_revision':1}).status_code
    else:
        got=server.biz_draft_submit(task_id=tid,revision=1)
        status=200 if got['ok'] else got['error']['status']
    assert status==(200 if case[-1] else 409)
    detail=bclient.get(url,headers=bearer('clerk-key')).json()
    assert bool(detail['pending_review']) is case[-1] and not detail['final_artifact']
