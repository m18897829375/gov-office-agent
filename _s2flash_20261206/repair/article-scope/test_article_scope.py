import json,pytest
from copy import deepcopy
from pathlib import Path
from test_business_mcp import brt,bclient,server,bearer,open_task
from test_notice_first_draft import validate
out=Path(__file__).resolve().parent
cases=json.loads((out/'cases.json').read_bytes())
packet=next(p for p in json.loads((out.parents[1]/'evaluation/old-prompt-mixed/reviewer/packets.json').read_bytes()) if p['id'].startswith('931d78d41'))
title='东区资料室会议记录归档办法'
citation=f'《{title}》第三条'
waiver='本事项不要求每周报送进展情况，不设考核'
attribution='按照'+citation+'，'+waiver
def material(source,body):
    data=deepcopy(packet['input'])
    ref=data['references'][0]
    lead,record=ref['text'].split('\n',1)
    terms={'same':waiver,'two':'本事项不要求每周报送进展情况。不设考核','weekly':'本事项不要求每周报送进展情况','conditional':'仅限夜班，'+waiver,'object':'本事项不要求每周报送验收清单，不设考核','assessment':'不设考核','other':'第四条　'+waiver}
    if source in terms:ref['text']=lead+terms[source]+'。\n'+record
    if source=='record':ref['text']=lead+'\n本次办理记录：'+waiver+'。\n'+record
    if source=='style':data['references'].append({'doc_id':'style-2','title':title+'（格式参考）','text':lead+waiver+'。'})
    replacement={'original':attribution,'record':'本次办理记录明确，'+waiver,'separate':'按照'+citation+'，现将办理情况报告如下。'+waiver,'synonym':attribution.replace('不要求','无需'),'switch':'按照'+citation+'，本次办理记录另载，'+waiver,'positive':'按照'+citation+'，归档后向演练县办公室报告办理情况'}
    return data,packet['draft'].replace(attribution,replacement[body])
@pytest.mark.parametrize('case',cases,ids=[c[0] for c in cases])
def test_whole(case):
    _,source,body,want=case
    v=validate(*material(source,body),False)['validation']
    assert v['ok'] is want,v
@pytest.mark.parametrize('route',['mcp','http'])
@pytest.mark.parametrize('case',cases,ids=[c[0] for c in cases])
def test_routes(bclient,server,case,route):
    _,source,body,want=case
    data,draft=material(source,body)
    tid=open_task(bclient,input_data=data)
    w=server.biz_draft_write(task_id=tid,content=draft)
    assert w['ok'] and w['validation']['ok'] is want,w
    url='/v1/scenarios/tasks/'+tid
    if route=='http':status=bclient.post(url+'/submit',headers=bearer('clerk-key'),json={'expected_revision':1}).status_code
    else:
        v=server.biz_draft_submit(task_id=tid,revision=1)
        status=200 if v['ok'] else v['error']['status']
    assert status==(200 if want else 409)
    detail=bclient.get(url,headers=bearer('clerk-key')).json()
    assert bool(detail['pending_review']) is want and not detail['final_artifact']
