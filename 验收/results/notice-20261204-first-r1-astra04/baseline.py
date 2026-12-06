import hashlib
import json
import sys
from pathlib import Path
from observe import ROOT,read,save
old=ROOT.parent/"notice-20261204-complete01"
source=ROOT.parent/"notice-20261204-final01/frozen/harness-v1"
sys.path[:0]=[str(source),str(source/"src")]
from scenarios.validators import validate_s2

def metric(text,data):
    v=validate_s2(data,text,assemble=False,date_cn="",model_raw=text,request_id="offline")
    checks={e["name"]:e["in_text"] for e in v["elements_table"]}
    checks.setdefault("contact",False)
    return {"format":int(v["format_check"]["ok"]),"format_fields":v["format_check"]["detail"],"element_fields":checks,"elements":sum(checks.values())/len(checks)}
if __name__=="__main__":
    rows=[]
    for case in sorted((old/"cases").iterdir()):
        task=read(case/"detail.json")
        p=old/"runtime/artifacts"/task["id"]/"r0001/draft.md"
        r=task["revisions"][0]
        raw=p.read_bytes()
        sha=hashlib.sha256(raw).hexdigest()
        assert sha==r["artifact_digest"].split(":")[1]
        row={"case":case.name,"artifact":str(p),"sha256":sha,"session":r["dsh_session_id"],"displayed_revision":task["current_revision"],"initial_wall_s":read(case/"result.json")["wall_s"],"pending_review":task["pending_review"],**metric(raw.decode(),task["input"])}
        rows.append(row)
    save(ROOT/"historical-r1-baseline.json",rows)
    print([(r["case"],r["format"],r["elements"],r["displayed_revision"]) for r in rows])
