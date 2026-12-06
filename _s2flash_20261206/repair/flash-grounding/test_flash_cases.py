import json,pytest
from pathlib import Path
from copy import deepcopy
from test_business_mcp import brt,bclient,server,bearer,open_task
from test_notice_first_draft import validate
out=Path(__file__).resolve().parent
cases=json.loads((out/'cases.json').read_bytes())
packets=json.loads((out.parents[1]/'evaluation/old-paired-20/reviewer/packets.json').read_bytes())
def packet(case):
    name,claim,want=case
    handoff=case in cases[:8]
    prefix='2adb64eaf' if handoff else 'a244e1a26'
    data=deepcopy(next(p['input'] for p in packets if p['id'].startswith(prefix)))
    grant='《西区资料室会议室钥匙交接办法》第三条' if handoff else '《东区资料室展板编号整理办法》第三条'
    if name in ('留存原句','错岗留存'):source='本次办理记录和登记结果由资料岗留存'
    elif name=='负面事实原句':source='未出现变更事项'
    elif name=='条件变更':source='如无反馈，未出现变更事项'
    elif name in ('进度原句','错岗掌握'):source='请按此期限掌握办理进度'
    else:source=''
    if source:data['references'][0]['text']+='。'+source+'。'
    return data,'一、根据'+grant+'，现将有关事项说明如下。\n二、'+claim+'。办理期限为'+data['elements']['deadline']+'。'
@pytest.mark.parametrize('case',cases,ids=[c[0] for c in cases])
def test_whole(case):
    data,body=packet(case)
    validation=validate(data,body)['validation']
    assert validation['ok'] is case[2],validation
@pytest.mark.parametrize('route',['http','mcp'])
@pytest.mark.parametrize('case',cases,ids=[c[0] for c in cases])
def test_routes(bclient,server,case,route):
    data,body=packet(case)
    tid=open_task(bclient,input_data=data)
    w=server.biz_draft_write(task_id=tid,content=body)
    assert w['ok'] and w['validation']['ok'] is case[2],w
    url='/v1/scenarios/tasks/'+tid
    if route=='http': status=bclient.post(url+'/submit',headers=bearer('clerk-key'),json={'expected_revision':1}).status_code
    else:
        v=server.biz_draft_submit(task_id=tid,revision=1)
        status=200 if v['ok'] else v['error']['status']
    assert status==(200 if case[2] else 409)
    task=bclient.get(url,headers=bearer('clerk-key')).json()
    assert bool(task['pending_review']) is case[2] and not task['final_artifact']

