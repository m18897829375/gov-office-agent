"""Reconcile every first submit with the committed database independently of the HTTP status."""
import hashlib
import json
import sqlite3
from observe import ROOT,save,read
from baseline import metric
def digest(blob):
    return hashlib.sha256(blob).hexdigest()
def extract():
    db=sqlite3.connect((ROOT/"runtime/review.db").as_uri()+"?mode=ro",uri=True)
    db.row_factory=sqlite3.Row
    tasks=[dict(r) for r in db.execute("select * from review_tasks")]
    rows=[]
    for dest in sorted((ROOT/"cases").iterdir()):
        if not (dest/"result.json").exists():continue
        r=read(dest/"result.json")
        data=read(dest/"input.json")
        matches=[t for t in tasks if json.loads(t["input_json"])==data]
        row={"case":dest.name,"first_http":r.get("http"),"post_s":r.get("post_s"),"visible_s":r.get("visible_s"),"visible_revision":r.get("visible_r"),"visible_sha256":r.get("visible_sha256"),"observed_state":r.get("state"),"observed_review_revision":(r.get("pending_review") or {}).get("revision"),"same_input_task_count":len(matches),"first_pass_before_content_review":False,"form_request_matches":(dest/"submitted.json").exists() and read(dest/"submitted.json")["input"]==data}
        if not matches:
            rows.append(row)
            continue
        assert len(matches)==1
        task=matches[0]["id"]
        revisions=[dict(v) for v in db.execute("select * from revisions where task_id=? order by revision",(task,))]
        revs=[{k:v[k] for k in ("revision","parent_revision","source","dsh_session_id","content_digest","artifact_digest","artifact_path","created_at")} for v in revisions]
        reviews=[dict(v) for v in db.execute("select revision,state_after,created_at from reviews where task_id=? order by created_at",(task,))]
        sessions=[]
        for p in sorted((ROOT/"runtime/dsh").glob("*/meta.json")):
            m=read(p)
            if m.get("business_task_id")!=task:continue
            events=[json.loads(l) for l in (p.parent/"events.jsonl").read_text(encoding="utf8").splitlines() if l.strip()]
            sessions.append({"label":p.parent.name,"session_id":m.get("session_id"),"profile":m.get("profile"),"exit":m.get("exit_code"),"calls":[{"call_id":e["callId"],"tool":e["tool"]} for e in events if e.get("type")=="tool_call"]})
        save(dest/"revision-chain.json",revs)
        save(dest/"audit-sessions.json",sessions)
        save(dest/"review-chain.json",reviews)
        row.update(task=task,revisions=len(revs),reviews=reviews,sessions=len(sessions))
        if revs:
            rev=revisions[0]
            assert rev["revision"]==1
            raw=(ROOT/"runtime"/rev["artifact_path"]).read_bytes()
            sha=digest(raw)
            assert "sha256:"+sha==rev["artifact_digest"]==rev["content_digest"] and raw==rev["content"].encode("utf8")
            (dest/"first-persisted.md").write_bytes(raw)
            row.update(r1_sha256=sha,r1_session=rev["dsh_session_id"],r1_validation=json.loads(rev["validation_json"]).get("ok"),**metric(raw.decode(),data))
            row["first_pass_before_content_review"]=bool(row["form_request_matches"] and r.get("http")==201 and row["visible_revision"]==row["observed_review_revision"]==1 and row["observed_state"]=="pending_review" and row["visible_sha256"]==sha==r.get("r1_sha256") and r.get("visible_s",99999)<=180 and row["format"]>=0.95 and row["elements"]>=0.90 and row["r1_validation"] and any(s["session_id"]==row["r1_session"] and s["profile"]=="biz" for s in sessions))
        rows.append(row)
    save(ROOT/"reconciled.json",rows)
    print([(r["case"],r["first_pass_before_content_review"]) for r in rows])
if __name__=="__main__":extract()
