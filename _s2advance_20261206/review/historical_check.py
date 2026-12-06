"""Independently join raw timelines, SQLite revisions, native tool receipts and audit commits."""
from collections import Counter
from contextlib import closing
from pathlib import Path
import hashlib
import json
import sqlite3
from math import ceil

ROOT=Path(__file__).resolve().parents[2]
RUN=ROOT/"_s2advance_20261206"
def read(p): return json.loads(p.read_bytes())
def records(p): return [json.loads(x) for x in p.read_bytes().splitlines() if x.strip()]
def sha(b): return "sha256:"+hashlib.sha256(b).hexdigest()

def check():
    all_rows=read(RUN/"attribution/comparison-480.json")
    closed=read(RUN/"attribution/losses-36.json")
    check_rows=[]
    for n in [5,20]:
        drows=[r for r in all_rows if r["version"]=="D" and r["load"]==n]
        time_values={k:[] for k in ["body","editable","ready"]}
        for r in drows:
            ev=records(ROOT/r["folder"]/"timeline.jsonl")
            start=next(x["ms"] for x in ev if x["kind"]=="submit")
            for k,values in time_values.items():
                matches=[x for x in ev if x["kind"]==k]
                v=(matches[0]["ms"]-start)/1000 if matches else None
                assert v==r[k+"_s"]
                if v is not None:values.append(v)
        check_rows.append({"load":n,"denominator":len(drows),
             "metrics":{k:{"observed":len(v),"within180":sum(x<=180 for x in v),
              "all_p50":(sorted(v)+[None]*len(drows))[ceil(len(drows)*.5)-1],
              "all_p95":(sorted(v)+[None]*len(drows))[ceil(len(drows)*.95)-1]}
             for k,v in time_values.items()}})
    failure=[]
    for r in closed:
        events=records(ROOT/r["events"])
        timeline=records(ROOT/r["folder"]/"timeline.jsonl")
        final=next(e for e in timeline if e["kind"]=="http")
        meta=read(ROOT/r["meta"])
        assert meta["business_task_id"]==r["task"]
        dbfile=ROOT/r["db"]
        with closing(sqlite3.connect(dbfile.as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            db_rows=db.execute("select revision,content,content_digest,artifact_path from revisions where task_id=? order by revision",(r["task"],)).fetchall()
        assert len(db_rows)==len(r["revisions"])
        for rev,body,signature,path in db_rows:
            assert sha(body.encode())==signature==sha((dbfile.parent/path).read_bytes())
            receipt=[rr for rr in r["receipts"] if rr["task"]==r["task"] and rr["revision"]==rev and rr["sha"]==signature and not rr["dedup"] and not rr["replay"]]
            assert len(receipt)==1
            native=json.loads(events[receipt[0]["line"]-1]["result"])
            assert native["artifact"]["sha256"]==signature and native["task_id"]==r["task"]
            commits=[e for e in records(ROOT/r["journal"]) if e["task_id"]==r["task"] and e["phase"]=="commit" and e["payload"].get("idempotency_key")==native["idempotency_key"]]
            assert len(commits)==1
        if final["status"]!=201:
            assert str((ROOT/r["meta"]).resolve()) in final["response"]["error"]["message"]
            assert not any(e["kind"]=="body" for e in timeline)
            failure.append({"load":r["load"],"case":r["case"],"http":final["status"],"verified_versions":len(db_rows)})
    return {"main":check_rows,"failed_without_body":failure,"losses_cross_checked":len(closed),
            "submitted_rows":len(all_rows)}

if __name__=="__main__":
    print(json.dumps(check(),ensure_ascii=False,indent=2))
