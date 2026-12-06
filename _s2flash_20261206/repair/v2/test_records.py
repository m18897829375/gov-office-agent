import json,pytest
from pathlib import Path
from test_business_mcp import brt,bclient,server,bearer,open_task
from test_notice_first_draft import validate
out=Path(__file__).resolve().parent
cases=json.loads((out/'cases.json').read_bytes())
def packet(title,source,claim):
    data={'doc_type':'报告','elements':{'issuing_agency':'测试县办公室','main_recipient':'测试县政府','subject':'开展资料整理','basis':['《办理规定》第三条'],'contact':{'name':'资料岗','phone':'1234'}},'references':[{'doc_id':'basis-1','title':'办理规定','text':'第三条　资料组负责清点记录。'},{'doc_id':'record','title':title,'text':source}]}
    return data,'一、根据《办理规定》第三条，资料组负责清点记录。\n二、'+claim+'。'
@pytest.mark.parametrize('case',cases,ids=[r[0] for r in cases])
def test_validation(case):
    name,title,source,claim,want=case
    data,body=packet(title,source,claim)
    v=validate(data,body)['validation']
    assert v['ok'] is want,v
@pytest.mark.parametrize('route',['http','mcp'])
@pytest.mark.parametrize('case',cases[:6],ids=[r[0] for r in cases[:6]])
def test_routes(bclient,server,case,route):
    name,title,source,claim,want=case
    data,body=packet(title,source,claim)
    tid=open_task(bclient,input_data=data)
    write=server.biz_draft_write(task_id=tid,content=body)
    assert write['ok'] and write['validation']['ok'] is want,write
    url='/v1/scenarios/tasks/'+tid
    if route=='http':
        response=bclient.post(url+'/submit',headers=bearer('clerk-key'),json={'expected_revision':1})
        assert response.status_code==(200 if want else 409)
    else:
        response=server.biz_draft_submit(task_id=tid,revision=1)
        assert response['ok'] is want
        if not want:
            assert response['error']['status']==409
    task=bclient.get(url,headers=bearer('clerk-key')).json()
    assert bool(task['pending_review']) is want and not task['final_artifact']

