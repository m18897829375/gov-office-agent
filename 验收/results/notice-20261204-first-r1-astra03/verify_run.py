"""Verify provenance, counts, DSH linkage and the database/audit state after the batch."""
import hashlib,json,sqlite3
from observe import ROOT,read,save
cand="C" if ROOT.name.endswith("03") else "B"
expected=6 if cand=="C" else 10
db=sqlite3.connect((ROOT/"runtime/review.db").as_uri()+"?mode=ro",uri=True)
tasks=db.execute("select count(*) from review_tasks").fetchone()[0]
assert tasks==expected
official=[d for d in (ROOT/"cases").iterdir() if (d/"result.json").is_file()]
assert len(official)==expected
assert all(read(d/"submitted.json")["input"]==read(d/"input.json") for d in official)
rows=read(ROOT/"adjudicated.json")
assert len(rows)==expected
sessions=[read(p) for p in (ROOT/"runtime/dsh").glob("*/meta.json")]
assert all(m["profile"]=="biz" and (ROOT/"frozen/harness-v1/dsh/dsh-home").resolve()==__import__("pathlib").Path(m["dsh_home"]).resolve() for m in sessions)
linked=db.execute("select count(*),sum(case when coalesce(dsh_session_id,'')<>'' then 1 else 0 end) from revisions").fetchone()
missing_sessions=[{"task_id":t,"revision":n} for t,n in db.execute("select task_id,revision from revisions where coalesce(dsh_session_id,'')=''")]
assert linked[0]-linked[1]==len(missing_sessions)
mcp=ROOT/"frozen/harness-v1/mcp/business_server.py"
paths=[json.loads(l) for l in (ROOT/"child-processes.jsonl").read_text(encoding="utf8").splitlines()]
assert paths and all(r["script"]==str(mcp.resolve()) and r["sha256"]==hashlib.sha256(mcp.read_bytes()).hexdigest() for r in paths)
totals={"cases":tasks,"http_201":sum(r["first_http"]==201 for r in rows),"http_502":sum(r["first_http"]==502 for r in rows),"missing_session_rows":missing_sessions,"all_revisions_have_session":not missing_sessions,"revisions":linked[0],"revisions_with_session":linked[1],"DSH_sessions":len(sessions),"MCP_child_samples":len(paths),"initial_form_inputs_match":len(official),"models":read(ROOT/"provenance.json")["models"],"mock":read(ROOT/"engine.json")["mock"],"human":read(ROOT/"summary.json")["human"]}
save(ROOT/"verified-evidence.json",totals)
print(totals)
