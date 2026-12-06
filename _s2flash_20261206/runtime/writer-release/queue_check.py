"""Verify a waiting process can resume after graceful exit or loss of the writer."""
from pathlib import Path
import json
import multiprocessing as mp
import os
import sqlite3
import sys
import time

HERE=Path(__file__).resolve().parent
REPO=Path(os.environ.get("S2_QUEUE_CHECK_REPO",str(HERE/"candidate/harness-v1"))).resolve()
sys.path[:0]=[str(REPO),str(REPO/"src")]
from api.store import ApiStore
from api.errors import ApiError

def worker(db,booted,begin,entered,release,results,external=False):
    store=ApiStore(db)
    booted.set()
    begin.wait(60)
    start=time.monotonic()
    try:
        if external:
            conn=sqlite3.connect(db,timeout=5)
            conn.execute("BEGIN IMMEDIATE")
            entered.set()
            release.wait(60)
            conn.close()
        else:
            with store.serialize_notice_revision():
                entered.set()
                release.wait(60)
        results.put(dict(outcome="ok",elapsed=round(time.monotonic()-start,3)))
    except sqlite3.OperationalError as e:
        results.put(dict(outcome="sqlite_error",sqlite_code=getattr(e,"sqlite_errorname",None),elapsed=round(time.monotonic()-start,3)))
    except ApiError as e:
        results.put(dict(outcome=e.code,status=e.status,reason=e.details.get("reason"),elapsed=round(time.monotonic()-start,3)))

def run(name,crash=False,external=False,timeout=False):
    ctx=mp.get_context("spawn")
    folder=HERE/"qa"/name
    folder.mkdir(parents=True,exist_ok=False)
    db=str(folder/"api.db")
    ApiStore(db)
    def spawn(ext=False):
        boot,start,enter,release=[ctx.Event() for _ in range(4)]
        result=ctx.Queue()
        proc=ctx.Process(target=worker,args=(db,boot,start,enter,release,result,ext))
        proc.start()
        assert boot.wait(15)
        return proc,start,enter,release,result
    a,as_,ae,ar,aq=spawn(external)
    b,bs,be,br,bq=spawn()
    outcome={}
    try:
        as_.set()
        assert ae.wait(10)
        bs.set()
        assert not be.wait(.35)
        if external or timeout:
            result=bq.get(timeout=40)
            if external and os.environ.get("S2_QUEUE_CHECK_REPO"):
                assert result["outcome"]=="sqlite_error" and result["sqlite_code"]=="SQLITE_BUSY"
            else:
                assert result["status"]==504
                assert result["reason"]==("s2_writer_database_busy" if external else "s2_writer_queue_timeout")
            assert not be.is_set()
            outcome["blocked_attempt"]=result
        if crash:
            a.terminate()
            a.join(10)
            assert a.exitcode not in (0,None)
        else:
            ar.set()
            assert aq.get(timeout=10)["outcome"]=="ok"
            a.join(10)
            assert a.exitcode==0
        if not (external or timeout):
            assert be.wait(10)
            br.set()
            outcome["waiter"]=bq.get(timeout=10)
            assert outcome["waiter"]["outcome"]=="ok"
        b.join(10)
        assert b.exitcode==0
        # The sidecar can remain on disk while its OS lock is free.
        with ApiStore(db).serialize_notice_revision():pass
        with sqlite3.connect(db) as c:assert c.execute("pragma quick_check").fetchone()==("ok",)
        outcome.update(crash_owner=crash,external_writer=external,reopened=True,sqlite_quick_check="ok")
        (folder/"summary.json").write_text(json.dumps(outcome,indent=2),"utf8")
        print(name,outcome,flush=True)
    finally:
        # A killed multiprocessing.Event waiter may leave its bookkeeping lock held.
        if a.is_alive(): ar.set()
        if b.is_alive(): br.set()
        for proc in [a,b]:
            if proc.is_alive():proc.terminate()
            proc.join(10)

if __name__=="__main__":
    name=sys.argv[1]
    run(name,crash=name.startswith("crash"),external=name.startswith("external"),timeout=name.startswith("queue"))
