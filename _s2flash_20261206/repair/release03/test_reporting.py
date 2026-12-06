import json,pytest
from copy import deepcopy
from pathlib import Path
from test_business_mcp import brt,bclient,server,bearer,open_task
from test_notice_first_draft import validate
r=Path(__file__).resolve().parent
cases=json.loads((r/'cases.json').read_bytes())
d=r.parents[1]/'evaluation/old-final-mixed'
ks={p['id']:p for p in json.loads((d/'custodian/key.json').read_bytes())}
raw=next(p['input'] for p in json.loads((d/'reviewer/packets.json').read_bytes()) if ks[p['id']]['case']=='diag-04' and ks[p['id']]['load']==20)
grant,record=raw['references'][0]['text'].split('本次办理记录。')
waiver='本事项不要求每周报送进展情况，不设考核。'
assert waiver in record
def packet(case):
    name,claim,source,want=case
    data=deepcopy(raw)
    ref=data['references'][0]
    if source in ('missing','article','separate','wrong_record','no_grant'): ref['text']=ref['text'].replace(waiver,'')
    if source=='article':ref['text']=ref['text'].replace('本次办理记录。',waiver+'本次办理记录。')
    if source in ('separate','wrong_record'):
        data['references']=[ref,{'title':'本次办理记录','doc_id':'current','text':('事项：另一项核验。' if source=='wrong_record' else '')+waiver}]
    if source=='no_grant':ref['text']=ref['text'].replace('并将登记结果交资料岗','完成登记')
    if source=='conditional':ref['text']=ref['text'].replace(waiver,'仅限夜班，'+waiver)
    if source=='scope':ref['text']=ref['text'].replace(waiver,'仅限夜班。'+waiver)
    if source=='without_assess':ref['text']=ref['text'].replace('，不设考核','')
    if source=='conflict':ref['text']+='。请每周报送进展情况。'
    e=data['elements']
    return data,'一、根据'+e['basis'][0]+'，现将有关事项通知如下。办理期限为'+e['deadline']+'。\n'+claim+'。'
@pytest.mark.parametrize('case',cases,ids=[c[0] for c in cases])
def test_draft(case):
    v=validate(*packet(case))['validation']
    assert v['ok'] is case[-1],v
@pytest.mark.parametrize('route',['http','mcp'])
@pytest.mark.parametrize('case',cases,ids=[c[0] for c in cases])
def test_routes(bclient,server,case,route):
    d,body=packet(case)
    tid=open_task(bclient,input_data=d)
    w=server.biz_draft_write(task_id=tid,content=body)
    assert w['ok'] and w['validation']['ok'] is case[-1],w
    url='/v1/scenarios/tasks/'+tid
    if route=='http':status=bclient.post(url+'/submit',headers=bearer('clerk-key'),json={'expected_revision':1}).status_code
    else:
        got=server.biz_draft_submit(task_id=tid,revision=1)
        status=200 if got['ok'] else got['error']['status']
    assert status==(200 if case[-1] else 409)
    task=bclient.get(url,headers=bearer('clerk-key')).json()
    assert bool(task['pending_review']) is case[-1] and not task['final_artifact']
