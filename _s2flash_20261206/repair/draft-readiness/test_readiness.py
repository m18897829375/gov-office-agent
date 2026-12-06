import json,pytest
from copy import deepcopy
from pathlib import Path
from test_business_mcp import brt,bclient,server,bearer,open_task
from test_notice_first_draft import validate
r=Path(__file__).resolve().parent
cases=json.loads((r/'cases.json').read_bytes())
p=next(x for x in json.loads((r.parents[1]/'evaluation/old-prompt-mixed/reviewer/packets.json').read_bytes()) if x['id'].startswith('931a2d90e'))
def form(case):
    name,claim,extra,want=case
    data=deepcopy(p['input'])
    if extra:data['references'][0]['text']+='。'+extra+'。'
    e=data['elements']
    text='一、根据'+e['basis'][0]+'，现将有关事项通知如下。二、'+claim+'。本次办理期限为'+e['deadline']+'。'
    return data,text
@pytest.mark.parametrize('case',cases,ids=[x[0] for x in cases])
def test_whole(case):
    data,text=form(case)
    v=validate(data,text)['validation']
    assert v['ok'] is case[-1],v
@pytest.mark.parametrize('route',['http','mcp'])
@pytest.mark.parametrize('case',cases,ids=[x[0] for x in cases])
def test_routes(bclient,server,case,route):
    d,text=form(case);tid=open_task(bclient,input_data=d)
    w=server.biz_draft_write(task_id=tid,content=text)
    assert w['ok'] and w['validation']['ok'] is case[-1],w
    url='/v1/scenarios/tasks/'+tid
    if route=='http':status=bclient.post(url+'/submit',headers=bearer('clerk-key'),json={'expected_revision':1}).status_code
    else:
        v=server.biz_draft_submit(task_id=tid,revision=1)
        status=200 if v['ok'] else v['error']['status']
    assert status==(200 if case[-1] else 409)
    detail=bclient.get(url,headers=bearer('clerk-key')).json()
    assert detail['head']['revision']==1 and bool(detail['pending_review']) is case[-1] and not detail['final_artifact']
def test_edit_resolves_slot(bclient,server):
    data,bad=form(cases[0])
    tid=open_task(bclient,input_data=data)
    w=server.biz_draft_write(task_id=tid,content=bad)
    assert w['ok'] and not w['validation']['ok']
    assert server.biz_draft_submit(task_id=tid,revision=1)['error']['status']==409
    _,good=form(cases[9])
    w2=server.biz_draft_write(task_id=tid,content=good,source='manual')
    assert w2['ok'] and w2['revision']==2 and w2['validation']['ok'],w2
    assert server.biz_draft_submit(task_id=tid,revision=2)['ok']
    task=bclient.get('/v1/scenarios/tasks/'+tid,headers=bearer('clerk-key')).json()
    assert task['head']['revision']==2 and task['pending_review'] and not task['final_artifact']
