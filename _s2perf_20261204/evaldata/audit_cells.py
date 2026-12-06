"""Independently join raw submissions, revisions, audit events and live DSH session IDs."""
import hashlib
import collections
import json
from datetime import datetime,timedelta,timezone
from pathlib import Path
from metrics import summarize
root=Path(__file__).resolve().parent
runner=root.parent/"runner"
tz=timezone(timedelta(hours=8))
def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))
def audit_events(runtime):
    by_task=collections.defaultdict(list)
    for line in (runtime/"review_audit.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            event=json.loads(line)
            by_task[event["task_id"]].append(event)
    return by_task
def utc_time(value):
    t=datetime.fromisoformat(value)
    return (t if t.tzinfo else t.replace(tzinfo=tz)).astimezone(timezone.utc)
def analyze(folder,cache):
    manifest=runner/(folder.name+".manifest.json")
    meta=read(manifest) if manifest.exists() else []
    expected=(meta["cases"] if isinstance(meta,dict) else meta) if manifest.exists() else ["smoke-fixture-01"] if folder.name=="smoke-direct" else []
    folders=sorted(p for p in folder.iterdir() if p.is_dir())
    if not expected or len(folders)!=len(expected) or any(not (p/"result.json").exists() for p in folders):
        return None
    runtime=runner/(meta.get("runtime") or "runtime") if isinstance(meta,dict) else runner/"runtime"
    journal=runtime/"review_audit.jsonl"
    events=cache.setdefault(runtime,audit_events(runtime) if journal.exists() and runtime not in cache else cache.get(runtime,{}))
    arrivals=[]; outcomes=[]
    for p,case in zip(folders,expected):
        start=read(p/"started.json"); end=read(p/"result.json")
        assert start["case_id"]==end["case_id"]==case
        assert start["idempotency_key"]==end["idempotency_key"]
        req_id=start["idempotency_key"]
        arrivals.append({"request_id":req_id,"case_id":case})
        t0=utc_time(start["submitted_at"])
        t1=end.get("observation_end_at") or end.get("response_at") or (t0+timedelta(seconds=end["wall_s"])).isoformat()
        out={"request_id":req_id,"case_id":case,"submitted_at":t0.isoformat(),"observation_end":t1,
             "qualified":False,"http":end.get("http"),"evidence":p.relative_to(root.parent).as_posix()}
        recovered=(p/"recovered.json").exists() and not (p/"detail.json").exists()
        prefix="recovered-" if recovered else ""
        if (p/(prefix+"detail.json")).exists() and (p/(prefix+"sessions.json")).exists():
            detail=read(p/(prefix+"detail.json")); sessions=read(p/(prefix+"sessions.json"))
            tid=detail["id"]; sid=detail["dsh_session_id"]
            request=read(p/"request.json")
            ids=[s.get("session_id") for s in sessions["items"] if s.get("business_task_id")==tid]
            if not (tid==(read(p/"recovered.json")["task_id"] if recovered else end.get("task_id"))==sessions["task_id"] and detail["scenario_key"]=="S2" and detail["generator"]["mock"] is False and detail["generator"]["kind"]=="dsh" and sid in ids and request["scenario"]=="S2"):
                out["exclusion"]="missing genuine DSH session linkage"
            else:
                revisions=[r for r in detail["revisions"] if r.get("validation",{}).get("ok") is True]
                aud={e["fields"]["revision"]:e for e in events.get(tid,[]) if e["kind"]=="revision.created" and e["fields"].get("validation_ok") is True}
                if revisions:
                    rev=min(revisions,key=lambda r:r["revision"])
                    counterpart=aud.get(rev["revision"])
                    artifact=runtime/rev["artifact_path"] if rev.get("artifact_path") else None
                    digest="sha256:"+hashlib.sha256(artifact.read_bytes()).hexdigest() if artifact and artifact.is_file() else None
                    if digest and counterpart and counterpart["fields"].get("content_digest")==rev.get("content_digest")==rev.get("artifact_digest")==digest:
                        ready=utc_time(rev["created_at"])
                        out.update(qualified=True,revision=rev["revision"],task_id=tid,session_id=sid,artifact_sha256=digest,
                                   ready_at=ready.isoformat(),audit_at=utc_time(counterpart["ts"]).isoformat(),
                                   client_visible_at=end["response_at"],http_wall_s=end.get("post_wall_s"),state=detail["state"])
                if not out["qualified"]:
                    out["issues"]=[issue["code"] for issue in (detail.get("validation") or {}).get("issues",[])]
        if out["qualified"]:
            response=read(p/"response.json") if (p/"response.json").exists() else {}
            front_ok=(end.get("http")==201 and response.get("task_id")==out["task_id"]
                      and (response.get("validation") or {}).get("ok") is True and bool(response.get("content")))
            if recovered or not front_ok:
                out.update(qualified=False,server_recovered_qualified=True,client_visible_at=None)
            else:
                out["client_response_revision"]=response.get("revision")
        outcomes.append(out)
    stats=summarize(arrivals,outcomes)
    server_including_recovered=[{**o,"qualified":o["qualified"] or o.get("server_recovered_qualified",False)} for o in outcomes]
    server_stats=summarize(arrivals,server_including_recovered)
    for key,value in server_stats.items():
        stats["server_"+key]=value
    client=[{**o,"ready_at":o.get("client_visible_at")} for o in outcomes]
    client_stats=summarize(arrivals,client)
    for key,value in client_stats.items():
        stats["client_"+key]=value
    stats["client_all_p50_s"]=client_stats["all_arrivals_p50_s"]
    stats["client_all_p95_s"]=client_stats["all_arrivals_p95_s"]
    stats["client_within_180s"]=client_stats["within_180s"]
    stats["issues"]=dict(collections.Counter(k for o in outcomes for k in o.get("issues",[])))
    stats["http"]=dict(collections.Counter(str(o["http"]) for o in outcomes))
    return {"cell":folder.name,"manifest":manifest.name if manifest.exists() else None,"metrics":stats,"outcomes":outcomes}
if __name__=="__main__":
    from argparse import ArgumentParser
    parser=ArgumentParser();parser.add_argument("--write", action="store_true");args=parser.parse_args()
    events={}
    for folder in sorted((runner/"cells").iterdir()):
        if not folder.is_dir():continue
        report=analyze(folder,events)
        if report:
            if args.write:
                destination=root/"audited";destination.mkdir(exist_ok=True)
                (destination/(folder.name+".json")).write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
            print(folder.name,report["metrics"]["n"],report["metrics"]["qualified"],report["metrics"]["all_arrivals_p50_s"],report["metrics"]["all_arrivals_p95_s"])







