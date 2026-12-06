"""Recompute paired estimates from actual browser events, verify the first displayed revision."""
from collections import Counter
from contextlib import closing
from math import ceil
from pathlib import Path
import hashlib
import json
import sqlite3
import sys
R=Path(__file__).resolve().parents[1]
ROOT=R.parent

def read(f):return json.loads(f.read_bytes())
def timeline(f):return [json.loads(s) for s in f.read_bytes().splitlines() if s.strip()]
def sha(b):return "sha256:"+hashlib.sha256(b).hexdigest()
def quant(vals,fraction):
    vals=sorted(float("inf") if v is None else v for v in vals)
    v=vals[ceil(len(vals)*fraction)-1] if vals else float("inf")
    return round(v,3) if v!=float("inf") else None

def check(live):
    plan=read(R/"field/plan.json")
    materials={r["id"]:r for r in read(ROOT/"_s2repair_20261205/field/materials-v2.json")}
    rows=[]
    for i,(label,n) in enumerate(plan["order"],1):
        w=live/f"{i}-{label}-{n}"
        runtime=w/"runtime"
        p=read(w/"prepared.json")
        assert p["pacer"]=="http://127.0.0.1:6020/v1" and "--engine" in p["cmd"] and "dsh" in p["cmd"]
        bindings={x["case"]:x for x in read(w/"operation-audit.json")}
        jobs=read(w/"pacer-jobs.json")
        assert any(j["release_ts"] and j["path"].endswith("/chat/completions") for j in jobs)
        with closing(sqlite3.connect((runtime/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
            for case in plan[f"cases{n}"]:
                folder=w/"cases"/case
                assert read(folder/"input.json")==materials[case]["input"]
                ev=timeline(folder/"timeline.jsonl")
                assert len([e for e in ev if e["kind"]=="request"])==1
                submitted=next(e["ms"] for e in ev if e["kind"]=="submit")
                http=next(e for e in ev if e["kind"]=="http")
                task=bindings[case]["task"]
                assert bindings[case]["operation_bound"] and all(s["native_session_matches"] for s in bindings[case]["related_sessions"])
                header=read(folder/"engine.json")
                assert header["mock"] is False and header["kind"]=="dsh"
                result={"label":label,"load":n,"case":case,"sufficient":materials[case]["sufficient"],"http":http["status"],"session_count":len(bindings[case]["related_sessions"])}
                for kind in ("body","editable","ready"):
                    e=next((e for e in ev if e["kind"]==kind),None)
                    result[kind]=(e["ms"]-submitted)/1000 if e else None
                    if not e: continue
                    version=db.execute("select content,artifact_path,content_digest,dsh_session_id from revisions where task_id=? and revision=?",(task,e["rev"])).fetchone()
                    assert e["body"]==version[0] and sha((runtime/version[1]).read_bytes())==version[2]==sha(e["body"].encode())
                    assert e["session_id"]==version[3] and version[3] in [s["session"] for s in bindings[case]["related_sessions"]]
                    if kind=="ready":assert e["validation"]["ok"]
                    if kind=="body":result["r1"]=e["rev"]==1
                if result["ready"] is not None: assert result["body"] is not None
                rows.append(result)
    groups=[]
    for label,n in plan["order"]:
        for stratum in ("all","sufficient","insufficient"):
            part=[r for r in rows if r["label"]==label and r["load"]==n and
                (stratum=="all" or r["sufficient"]==(stratum=="sufficient"))]
            data={"label":label,"load":n,"stratum":stratum,"n":len(part),"http":dict(Counter(r["http"] for r in part)),"r1":sum(r.get("r1",False) for r in part)}
            for kind in ("body","editable","ready"):
                v=[r[kind] for r in part]
                data[kind]={"n":sum(x is not None for x in v),"within180":sum(x is not None and x<=180 for x in v),
                    "all_p50":quant(v,.5),"all_p95":quant(v,.95),"observed_p50":quant([x for x in v if x is not None],.5),"observed_p95":quant([x for x in v if x is not None],.95)}
            groups.append(data)
    return {"rows":rows,"groups":groups}

if __name__=="__main__":
    result=check(Path(sys.argv[1]).resolve())
    print(json.dumps(result,ensure_ascii=False,indent=2))
