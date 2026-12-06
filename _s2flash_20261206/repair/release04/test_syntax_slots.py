import json,pytest
from copy import deepcopy
from pathlib import Path
from test_business_mcp import brt,bclient,server,bearer,open_task
from test_notice_first_draft import validate
r=Path(__file__).resolve().parent
project=r.parents[1]
cases=json.loads((r/'cases.json').read_bytes())
rt=project/'runtime/runs/old-syntax20'
task=json.loads((rt/'cases/field-61/detail.json').read_bytes())['task']
d=project/'evaluation/old-syntax-mixed'
keys={p['id']:p for p in json.loads((d/'custodian/key.json').read_bytes())}
pk=next(p for p in json.loads((d/'reviewer/packets.json').read_bytes()) if keys[p['id']]['case']=='field-46' and keys[p['id']]['load']==20)
cases.extend([['field46-real','','',False],['field61-r1','','',True],['field61-r2','','',False],['field61-r2-without-slot','','',True]])
def packet(case):
    name,claim,extra,want=case
    if name=='field46-real':return pk['input'],pk['draft']
    data=deepcopy(task['input'])
    if name.startswith('field61-'):
        n='r0001' if name.endswith('r1') else 'r0002'
        draft=(rt/f'runtime/artifacts/task-0018/{n}/draft.md').read_text('utf8')
        if name.endswith('without-slot'):draft=draft.replace('【待核：登记结果交付属附加交办条件，具体口径请人工核对】','')
        return data,draft
    if claim=='LONG':claim='【待核：'+'需要核实。\n'*250+'】'
    if extra=='DUPLICATE':
        data['elements']['basis'].append('《第二办理办法》第三条')
        data['references'].append({'doc_id':'other','title':'第二办理办法','text':'第三条　应保留核对记录。'})
    elif extra:data['references'][0]['text']+='。'+extra+'。'
    e=data['elements']
    return data,'一、根据'+'、'.join(e['basis'])+'，现将有关事项通知如下。办理期限为'+e['deadline']+'。\n'+claim+'。'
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
