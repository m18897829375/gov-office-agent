"""Isolated real loopback HTTP API, one shared business store, independent S2 MCP writers."""
import json,multiprocessing as mp,os,socket,sys,threading,time
from pathlib import Path
from contention import module
R=Path(__file__).resolve().parent
H=R/'candidate/harness-v1'
sys.path[:0]=[str(H),str(H/'src'),str(H/'tests')]
def send(port,task,body,run,barrier):
    os.environ.update(BIZ_API_BASE=f'http://127.0.0.1:{port}',BIZ_LINKS_PATH=str(run/'mcp-links.ndjson'))
    m=module(H/'mcp/business_server.py')
    import httpx
    m.set_http_client(httpx.Client(base_url=m.api_base(),trust_env=False))
    meta={'session_id':f'worker-{task}','call_id':f'{task}:r1'}
    barrier.wait(90)
    assert not m.biz_draft_write(task_id=task,content='',_dsh=meta)['ok']
    for i in range(3):
        got=m.biz_draft_write(task_id=task,content=body,_dsh=meta)
        assert got['ok'] and got['revision']==1,got
    result=m.biz_draft_submit(task_id=task,revision=1,_dsh=meta)
    assert result['ok'],result
def main():
    from test_business_mcp import build_runtime,make_client,ScenarioOptions,FixtureGenerator,SCENARIO_POLICY,open_task,valid_s2_body,bearer
    import uvicorn
    run=R/sys.argv[1]
    run.mkdir(exist_ok=False)
    rt=build_runtime(run/'business',policy_path=SCENARIO_POLICY)
    c=make_client(rt,scenario_options=ScenarioOptions(generator=FixtureGenerator()))
    ids=[open_task(c,idem=f'local{i}') for i in range(6)]
    receipts=[]
    async def app(scope,receive,send_response):
        async def intercept(event):
            if scope['type']=='http' and event['type']=='http.response.start' and scope['method']=='POST':
                receipts.append((dict(scope['headers'])[b'x-request-id'].decode(),scope['path'],event['status']))
            await send_response(event)
        await c.app(scope,receive,intercept)
    sock=socket.socket()
    sock.bind(('127.0.0.1',0))
    server=uvicorn.Server(uvicorn.Config(app,log_level='error',lifespan='off'))
    thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True)
    thread.start()
    try:
        for _ in range(300):
            if server.started: break
            time.sleep(.01)
        assert server.started
        ctx=mp.get_context('spawn')
        barrier=ctx.Barrier(len(ids))
        ps=[ctx.Process(target=send,args=(sock.getsockname()[1],t,valid_s2_body(),run,barrier)) for t in ids]
        for p in ps:p.start()
        for p in ps:p.join(100)
        assert all(p.exitcode==0 for p in ps)
        lines=[json.loads(line) for line in (run/'mcp-links.ndjson').read_bytes().splitlines()]
        assert len(lines)==len(receipts)==24
        assert sorted((r['http_request_id'],r['http_status']) for r in lines)==sorted((req,s) for req,path,s in receipts)
        for task in ids:
            detail=c.get('/v1/scenarios/tasks/'+task,headers=bearer('clerk-key')).json()
            assert detail['head']['revision']==1 and detail['pending_review'] and not detail['final_artifact']
        (run/'result.json').write_text(json.dumps(dict(tasks=ids,http_post_receipts=receipts,matching_link_rows=len(lines),revisions_per_task=1,pending_reviews=6,invalid_local_calls=6),indent=2),'utf8')
        print('6 tasks, 24 real HTTP receipts, 24 links, 6 revisions, 6 pending reviews')
    finally:
        server.should_exit=True
        thread.join(5)
        c.close()
        rt.close()
if __name__=='__main__':main()
