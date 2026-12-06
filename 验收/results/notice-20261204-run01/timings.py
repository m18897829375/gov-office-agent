"""Calculate elapsed wall time from first client submission, including gaps, retries and revisions."""
import datetime as dt
import json
import sys
from pathlib import Path
from replay import OUT,save
root=Path(sys.argv[1]).resolve() if len(sys.argv)>1 else OUT
def read(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def stamp(value):return dt.datetime.fromisoformat(value.replace("Z","+00:00"))
content_review={
    ("notice-20261204-complete01","complete-01"):True,
    ("notice-20261204-complete01","complete-02"):True,
    ("notice-20261204-complete01","complete-03"):True,
    ("notice-20261204-run01","new-07"):False,
    ("notice-20261204-run01","new-01"):False,
}
rows=[]
for p in sorted((root/"cases").glob("*/result.json")):
    d=p.parent
    initial=read(p)
    body=initial["body"]
    start=stamp(initial["start"])
    end=start+dt.timedelta(seconds=initial["wall_s"])
    eligible=bool(body.get("state")=="pending_review" and (body.get("validation") or {}).get("ok") is True)
    first_system_send=initial["wall_s"] if eligible else None
    last_rev=body.get("revision")
    status=body.get("state","HTTP "+str(initial["http"]))
    validation=(body.get("validation") or {}).get("ok")
    attempts=[{"kind":"initial","http":initial["http"],"elapsed_from_start_s":initial["wall_s"],"state":status,"validation":validation}]
    retry=d/"controlled-retry/result.json"
    if retry.exists():
        rr=read(retry);end=stamp(rr["start"])+dt.timedelta(seconds=rr["wall_s"])
        rb=rr["body"]; status=rb.get("state",str(rr["http"]))
        validation=(rb.get("validation") or {}).get("ok");last_rev=rb.get("revision")
        delta=(end-start).total_seconds();attempts.append({"kind":"separate-task-retry","http":rr["http"],"elapsed_from_start_s":delta,"state":status,"validation":validation})
        if first_system_send is None and status=="pending_review" and validation is True:first_system_send=delta
    if (d/"revision-response.json").exists():
        mod=read(d/"revision-response.json")
        view=read(d/("revised-view.json" if (d/"revised-view.json").exists() else "revision4-view.json"))
        end=stamp((d/"revision-end.txt").read_text(encoding="utf-8-sig").strip())
        status=mod["state"];last_rev=mod["revision"];validation=view.get("validation",{}).get("ok")
        delta=(end-start).total_seconds();attempts.append({"kind":"AI-revision","http":200,"elapsed_from_start_s":delta,"state":status,"validation":validation})
        if first_system_send is None and status=="pending_review" and validation is True:first_system_send=delta
    checked=content_review.get((root.name,d.name))
    rows.append({"case":d.name,"start_utc":start.isoformat(),"channel":initial["channel"],"attempts":attempts,"initial_response_s":round(initial["wall_s"],3),"session_retries_included":True,"latest_revision":last_rev,"last_state":status,"last_validation":validation,"first_system_valid_pending_s":first_system_send,"source_content_checked":checked,"first_source_checked_valid_pending_s":first_system_send if checked is True else None,"until_last_observed_result_s":round((end-start).total_seconds(),3)})
save(root/"wall-times.json",rows)
print(root.name,len(rows),[(r["case"],r["first_source_checked_valid_pending_s"]) for r in rows if r["first_source_checked_valid_pending_s"] is not None])

