"""Exercise real S2 submit HTTP handlers under shared store pressure, without a model."""
import argparse
import collections
import concurrent.futures
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import sys
import threading
import time
import traceback
import sqlite3

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]/"repair/release01/candidate/harness-v1"
sys.dont_write_bytecode=True
sys.path[:0]=[str(ROOT),str(ROOT/"src"),str(ROOT/"tests")]

def main(args):
    folder=HERE/args.name
    folder.mkdir(exist_ok=False)
    if args.store:
        repo=args.store.resolve().parents[1]
        sys.path[:0]=[str(repo),str(repo/"src"),str(repo/"tests")]
    elif args.after:
        # The same release tree is imported, except this single reviewed module.
        spec=importlib.util.spec_from_file_location("api.store",(args.store or HERE/"store_after.py").resolve())
        module=importlib.util.module_from_spec(spec)
        sys.modules["api.store"]=module
        spec.loader.exec_module(module)
    import api.scenarios as scenarios
    import httpx
    import uvicorn
    from test_business_mcp import build_runtime,make_client,ScenarioOptions,FixtureGenerator,SCENARIO_POLICY,open_task,valid_s2_body,bearer
    errors=[]
    orig=scenarios._translate
    def capture(error):
        if isinstance(error,sqlite3.OperationalError):
            errors.append(dict(error=str(error),sqlite_code=getattr(error,"sqlite_errorname",None),
                               frames=[dict(file=Path(f.filename).name,function=f.name,line=f.lineno,source=f.line)
                                  for f in traceback.extract_tb(error.__traceback__)]))
        return orig(error)
    scenarios._translate=capture
    rt=build_runtime(folder/"business",policy_path=SCENARIO_POLICY)
    appclient=make_client(rt,scenario_options=ScenarioOptions(generator=FixtureGenerator()))
    ids=[]
    for i in range(args.n):
        task=open_task(appclient,idem="scope-"+str(i))
        response=appclient.post(f"/v1/scenarios/tasks/{task}/drafts",headers=bearer("clerk-key"),
                json=dict(content=valid_s2_body(),revision=1,assemble=True))
        assert response.status_code==200,response.text[:200]
        ids.append(task)
    app=appclient.app
    sock=socket.socket()
    sock.bind(("127.0.0.1",0))
    base="http://127.0.0.1:"+str(sock.getsockname()[1])
    server=uvicorn.Server(uvicorn.Config(app,log_level="error",lifespan="off"))
    thread=threading.Thread(target=server.run,kwargs={"sockets":[sock]},daemon=True)
    thread.start()
    try:
        for _ in range(100):
            if server.started: break
            time.sleep(.05)
        assert server.started
        counts=[]
        action={}
        requests=ids*(2 if args.duplicate else 1)
        barrier=threading.Barrier(len(requests)+1)
        with httpx.Client(base_url=base,trust_env=False,timeout=60) as c:
            def send(task,synchronize):
                if synchronize:barrier.wait(20)
                start=time.monotonic()
                res=c.post("/v1/scenarios/tasks/"+task+"/submit",json={"gateway":True,"expected_revision":1},
                           headers={**bearer("clerk-key"),"Idempotency-Key":task+":1:submit"})
                payload=res.json()
                return dict(task=task,status=res.status_code,elapsed=round(time.monotonic()-start,3),
                            code=(payload.get("error") or {}).get("code"),state=payload.get("state"))
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(requests)) as pool:
                lock=app.state.gov.api.serialize_notice_revision() if args.hold else contextlib.nullcontext()
                with lock:
                    jobs=[pool.submit(send,t,True) for t in requests]
                    barrier.wait(20)
                    if args.hold:time.sleep(args.hold)
                first=[j.result() for j in jobs]
            for r in first:
                t=r["task"]
                current=c.get("/v1/scenarios/tasks/"+t,headers=bearer("clerk-key")).json()
                action[t]=dict(first=r,after_first=current["state"])
                if r["status"]!=200:
                    assert current["state"]=="draft"
                    action[t]["retry"]=send(t,False)
                repeated=send(t,False)
                assert repeated["status"]==200
        db=sqlite3.connect((folder/"business/review.db").resolve().as_uri()+"?mode=ro",uri=True)
        reviews=dict(db.execute("select task_id,count(*) from reviews group by task_id"))
        revs=dict(db.execute("select task_id,count(*) from revisions group by task_id"))
        assert all(reviews.get(t)==revs.get(t)==1 for t in ids)
        journal=[json.loads(l) for l in (folder/"business/journal.ndjson").read_text("utf8").splitlines()]
        for t in ids:
            rows=[r for r in journal if r["task_id"]==t and r["payload"].get("tool")=="biz.draft.submit"]
            assert sorted(r["phase"] for r in rows)==["begin","commit"]
        result=dict(simulated_peer_hold_s=args.hold,concurrency=args.n,after=args.after,duplicate_concurrent=args.duplicate,first_http=dict(collections.Counter(r["status"] for r in first)),
                    errors=errors,actions=action,reviews=reviews,one_submit_journal_pair_per_task=True)
        (folder/"result.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),"utf8")
        print(args.name,result["first_http"],"errors",len(errors))
    finally:
        server.should_exit=True
        thread.join(5)
        appclient.close()
        rt.close()

if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("name");p.add_argument("--after",action="store_true")
    p.add_argument("--store",type=Path);p.add_argument("--duplicate",action="store_true")
    p.add_argument("--hold",type=float,default=0);p.add_argument("--n",type=int,default=6)
    main(p.parse_args())
