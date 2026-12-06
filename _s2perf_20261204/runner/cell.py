import os, json, time, datetime, uuid, pathlib, sys, threading, concurrent.futures, httpx
from datetime import timezone
root=pathlib.Path(__file__).resolve().parent
def now(): return datetime.datetime.now(timezone.utc).isoformat()
def save(file,data): file.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf-8")
def run(label,cases,spacing=0,assemble=True):
    folder=root/"cells"/label
    folder.mkdir(parents=True,exist_ok=False)
    gate=threading.Barrier(len(cases))
    def one(pair):
        i,case=pair
        path=folder/f"{i:02}-{case['case_id']}"
        path.mkdir()
        key=str(uuid.uuid4())
        record=dict(cell=label,case_id=case["case_id"],idempotency_key=key)
        body=dict(scenario="S2",input=case["input"],submit=True,assemble=assemble)
        save(path/"request.json",body)
        with httpx.Client(base_url=os.environ.get("S2_BENCH_API","http://127.0.0.1:3321"),timeout=390,headers={"Authorization":"Bearer clerk-key"},trust_env=False) as client:
            gate.wait()
            time.sleep(i*spacing)
            start=time.monotonic()
            record.update(submitted_at=now())
            save(path/"started.json",record)
            try:
                response=client.post("/v1/scenarios/tasks",headers={"Idempotency-Key":key},json=body)
                record.update(http=response.status_code,post_wall_s=time.monotonic()-start,response_at=now())
                payload=response.json()
                save(path/"response.json",payload)
                tid=payload.get("task_id")
                if tid:
                    record["task_id"]=tid
                    for suffix,fn in [("","detail"),("/sessions","sessions")]:
                        resp=client.get("/v1/scenarios/tasks/"+tid+suffix)
                        resp.raise_for_status()
                        save(path/(fn+".json"),resp.json())
                    record["observation_end_at"]=now()
                record["outcome"]="observed" if tid else "failed"
            except Exception as exc:
                record.update(outcome="error",error=repr(exc))
            record["wall_s"]=time.monotonic()-start
            save(path/"result.json",record)
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(cases)) as ex: list(ex.map(one,enumerate(cases)))
if __name__=="__main__":
    cases=[json.loads(line) for line in pathlib.Path(sys.argv[2]).read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    run(sys.argv[1],cases[:int(sys.argv[3])])


