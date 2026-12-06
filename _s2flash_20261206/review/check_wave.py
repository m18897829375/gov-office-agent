"""Independent, read-only checks of browser timing, business revisions and audit chains."""
from collections import Counter
from contextlib import closing
import hashlib
import json
from math import ceil
from pathlib import Path
import sqlite3
import sys

def load(p):
    return json.loads(p.read_bytes())

def lines(p):
    return [json.loads(s) for s in p.read_bytes().splitlines() if s.strip()]

def digest(b):
    return "sha256:"+hashlib.sha256(b).hexdigest()

def distribution(values):
    finite=sorted(t for t in values if t is not None)
    def rank(n,p):
        i=ceil(n*p)
        return round(finite[i-1],3) if 0<i<=len(finite) else None
    return {"n":len(finite),"within180":sum(t<=180 for t in finite),
            "p50":rank(len(values),.50),"p95":rank(len(values),.95),
            "seen_p50":rank(len(finite),.50),"seen_p95":rank(len(finite),.95)}

def check(work):
    registry=load(work/"launch.json")["cases"]
    assertions={row["case"]:row for row in load(work/"operation-audit.json")}
    rt=work/"runtime"
    outcome=[]
    with closing(sqlite3.connect((rt/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
        for cid in registry:
            doc=work/"cases"/cid
            ev=lines(doc/"timeline.jsonl")
            req=[v for v in ev if v["kind"]=="request"]
            clicks=[v for v in ev if v["kind"]=="submit"]
            assert len(req)==len(clicks)==1
            op=assertions[cid]
            assert op["operation_bound"],cid
            http=next(v for v in ev if v["kind"]=="http")
            row={"case":cid,"http":http["status"],"task":op["task"],"r1":False}
            for event in ("body","editable","ready","visible_body"):
                first=next((v for v in ev if v["kind"]==event),None)
                row[event]=None if not first else (first["ms"]-clicks[0]["ms"])/1000
                if not first:
                    continue
                assert first["task_id"]==op["task"]
                if event=="visible_body":
                    assert first["viewport"]["visible"] and first["viewport"]["scroll_y"]==0
                    continue
                rev=db.execute("select content,content_digest,artifact_path,dsh_session_id from revisions where task_id=? and revision=?",
                               (op["task"],first["rev"])).fetchone()
                assert rev and first["body"]==rev[0] and rev[1]==digest(rev[0].encode())==digest((rt/rev[2]).read_bytes())
                assert first["session_id"]==rev[3] and any(s["session"]==rev[3] and s["native_session_matches"] for s in op["related_sessions"])
                if event=="body": row["r1"]=first["rev"]==1
                if event=="ready": assert first["validation"]["ok"]
            outcome.append(row)
    audits={}
    for name in ("audit.jsonl","review_audit.jsonl"):
        prev=""
        entries=lines(rt/name) if (rt/name).exists() else []
        for i,item in enumerate(entries,1):
            sig=item.pop("hash")
            assert item["seq"]==i and item["prev_hash"]==prev
            canonical=json.dumps(item,ensure_ascii=False,sort_keys=True,separators=(",",":"))
            assert sig==digest((prev+"|"+canonical).encode())
            prev=sig
        audits[name]=len(entries)
    with closing(sqlite3.connect((rt/"state.db").as_uri()+"?mode=ro",uri=True)) as db:
        src=[r[0].rstrip("\n") for r in db.execute("select line from journal_event order by id")]
    journal=(rt/"journal.ndjson").read_text("utf8").splitlines() if (rt/"journal.ndjson").exists() else []
    assert src==journal
    return {"wave":work.name,"submitted":len(outcome),"http":dict(Counter(v["http"] for v in outcome)),
            "times":{k:distribution([v[k] for v in outcome]) for k in ("body","visible_body","editable","ready")},
            "r1":sum(v["r1"] for v in outcome),"audit_rows":audits,"journal_rows":len(journal),"rows":outcome}

if __name__=="__main__":
    print(json.dumps([check(Path(s).resolve()) for s in sys.argv[1:]],ensure_ascii=False,indent=2))
