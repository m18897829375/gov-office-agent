"""Multiple independent MCP workers, each executing the production S2 write handler."""
import hashlib,importlib.util,json,multiprocessing as mp,os,sys,time
from pathlib import Path
from collections import Counter
ROOT=Path(__file__).resolve().parent

def module(path):
    spec=importlib.util.spec_from_file_location('bizserver',path)
    m=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m

def worker(tree,run,idx,n,gate):
    # Isolated HTTP adapter keeps a separate authoritative request/receipt stream.
    os.environ.update(BIZ_LINKS_PATH=str(run/'mcp-links.ndjson'),BIZ_API_BASE='http://local.test')
    m=module(tree/'harness-v1/mcp/business_server.py')
    import httpx
    replies=[]
    def respond(req):
        req_id=req.headers['X-Request-Id']
        replies.append(req_id)
        code=409 if len(replies)%9==0 else 200
        return httpx.Response(code,json={'revision':1},headers={'X-Request-ID':req_id})
    m.set_http_client(httpx.Client(base_url='http://local.test',transport=httpx.MockTransport(respond)))
    gate.wait(timeout=100)
    for i in range(n):
        result=m.biz_draft_write(content='正文',task_id=f'task-{idx}',scenario='S2',assemble=False,
                                 _dsh={'session_id':f'worker-{idx}','call_id':f'task-{idx}:r1'})
        assert bool(result['ok'])==((i+1)%9!=0)
    # Invalid tool arguments return before HTTP and must not invent a transport receipt.
    assert not m.biz_draft_write(content='',task_id=f'task-{idx}')['ok']
    assert len(replies)==n
    (run/f'worker-{idx}.json').write_text(json.dumps(replies),'utf8')

def main(name,tree):
    run=ROOT/name
    run.mkdir(exist_ok=False)
    nproc,count=8,160
    ctx=mp.get_context('spawn')
    gate=ctx.Barrier(nproc)
    workers=[ctx.Process(target=worker,args=(tree,run,i,count,gate)) for i in range(nproc)]
    for w in workers:w.start()
    for w in workers:w.join(150)
    assert all(w.exitcode==0 for w in workers),[w.exitcode for w in workers]
    expected={x for p in run.glob('worker-*.json') for x in json.loads(p.read_bytes())}
    lines=(run/'mcp-links.ndjson').read_bytes().splitlines()
    parsed=[]
    bad=[]
    for i,line in enumerate(lines,1):
        try:parsed.append(json.loads(line))
        except ValueError:bad.append(i)
    ids=[r['http_request_id'] for r in parsed]
    ordered=all([row['http_request_id'] for row in parsed if row['dsh_session_id']==f'worker-{i}']==json.loads((run/f'worker-{i}.json').read_bytes()) for i in range(nproc))
    result=dict(workers=nproc,handler_calls=len(expected),lines=len(lines),valid=len(parsed),bad_lines=bad,
                missing=sorted(expected-set(ids)),duplicated=len(ids)-len(set(ids)),extra=sorted(set(ids)-expected),
                per_worker_order=ordered,statuses=dict(Counter(r['http_status'] for r in parsed)),sha256=hashlib.sha256((run/'mcp-links.ndjson').read_bytes()).hexdigest())
    (run/'result.json').write_text(json.dumps(result,indent=2),'utf8')
    print({k:(len(v) if isinstance(v,list) else v) for k,v in result.items()})

if __name__=='__main__':main(sys.argv[1],Path(sys.argv[2]).resolve())

