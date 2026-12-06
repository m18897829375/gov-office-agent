import json,pytest
from copy import deepcopy
from pathlib import Path
from test_business_mcp import brt,bclient,server,bearer,open_task
from test_notice_first_draft import validate
r=Path(__file__).resolve().parent
root=r.parents[1]
rt=root/'runtime/runs/old-verified20'
task=json.loads((rt/'cases/field-37/detail.json').read_bytes())['task']
cases=json.loads((r/'cases.json').read_bytes())
cases.extend([[f'native-r{i}','','native',True] for i in range(1,5)])
qa=root/'evaluation/old37-expression'
qa_rows=json.loads((qa/'cases.json').read_bytes())
cases.extend([[x['id'],x['body'],'paired',x['expected_allowed']] for x in qa_rows])
def packet(case):
    name,claim,source,want=case
    if source=='paired':return json.loads((qa/'input.json').read_bytes()),claim
    data=deepcopy(task['input'])
    e=data['elements']
    d=e['deadline']
    if source=='native':
        n=int(name[-1])
        text=(rt/f'runtime/artifacts/task-0012/r{n:04d}/draft.md').read_text('utf8')
        return data,text
    ref=data['references'][0]
    if source=='article':
        ref['text']=ref['text'].replace('负责完成','于'+d+'负责完成')
    if source=='unrelated-date':
        ref['text']=ref['text'].replace('并将登记结果交资料岗。','并将登记结果交资料岗，另项采购期限为'+d+'。')
    if source=='no-record-date':ref['text']=ref['text'].replace('办理期限为'+d+'。','')
    if source=='conditional':ref['text']=ref['text'].replace('办理期限为','仅限夜班，办理期限为')
    if source=='conflict':ref['text']+='办理期限为2026年12月15日前。'
    if source=='other-actor':ref['text']=ref['text'].replace('各演练业务组负责完成','资产科负责完成')
    body='一、根据'+e['basis'][0]+'，现将有关事项通知如下。办理期限为'+d+'。\n'+claim.format(cite=e['basis'][0],date=d)+'。'
    return data,body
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
    taskrow=bclient.get(url,headers=bearer('clerk-key')).json()
    assert bool(taskrow['pending_review']) is case[-1] and not taskrow['final_artifact']


