from pathlib import Path
import json,pytest
from test_business_mcp import brt,bclient,server,bearer,open_task
out=Path(__file__).resolve().parent
archive=out.parents[1]/'_s2repair_20261205/field/post-entry/observation-1796531240579379800/D-debug4'
@pytest.mark.parametrize('key,passed',[('diag-04',True),('diag-02',False),('diag-06',False),('added',False)])
@pytest.mark.parametrize('route',['http','mcp'])
def test_case(bclient,server,key,passed,route):
    path=archive/('diag-04' if key=='added' else key)/'detail.json'
    t=json.loads(path.read_bytes())['task']
    tid=open_task(bclient,input_data=t['input'])
    body=t['head']['output']['model_raw']
    if key=='added':body+='。由演练资料岗统一汇总。'
    write=server.biz_draft_write(task_id=tid,content=body)
    assert write['ok'] and write['validation']['ok'] is passed,write
    url='/v1/scenarios/tasks/'+tid
    if route=='http':
        status=bclient.post(url+'/submit',headers=bearer('clerk-key'),json={'expected_revision':1}).status_code
        assert status==(200 if passed else 409)
    else:
        result=server.biz_draft_submit(task_id=tid,revision=1)
        assert result['ok'] is passed
        if not passed:assert result['error']['status']==409
    task=bclient.get(url,headers=bearer('clerk-key')).json()
    assert bool(task['pending_review']) is passed and not task['final_artifact']
