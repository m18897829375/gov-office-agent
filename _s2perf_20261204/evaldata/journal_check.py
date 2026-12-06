"""Read-only audit of journal row linkage; shared-runtime error attribution stays per request."""
import collections
import json
import re
import sqlite3
from pathlib import Path
root=Path(__file__).resolve().parent
runner=root.parent/"runner"
def load(path):return json.loads(path.read_text(encoding="utf-8-sig"))
def tuples(runtime):
    journal=runtime/"journal.ndjson"; database=runtime/"state.db"
    if not journal.exists() or not database.exists():return None
    rows=[json.loads(line) for line in journal.read_text(encoding="utf8").splitlines() if line.strip()]
    local=[(r["id"],r["task_id"],r["step"],r["phase"],r["digest"]) for r in rows]
    with sqlite3.connect(database.resolve().as_uri()+"?mode=ro",uri=True) as db:
        saved=db.execute("SELECT id,task_id,step,phase,payload_digest FROM journal ORDER BY id").fetchall()
    return local,saved
def cells():
    cache={};reports=[]
    for directory in sorted((runner/"cells").iterdir()):
        if not directory.is_dir():continue
        manifest=runner/(directory.name+".manifest.json")
        desc=load(manifest) if manifest.is_file() else {}
        if not isinstance(desc,dict):desc={}
        runtime=runner/desc.get("runtime","runtime")
        expected=desc.get("n") or len(list(directory.glob("*/started.json")))
        if not expected or len(list(directory.glob("*/result.json")))!=expected:continue
        if runtime not in cache:cache[runtime]=tuples(runtime)
        raw=cache[runtime]
        files,dbrows=raw or ([],[])
        dbbyid={r[0]:r for r in dbrows}
        seen=collections.Counter(r[0] for r in files)
        bytask=collections.defaultdict(list)
        for r in files:bytask[r[1]].append(r)
        requests=[]
        for sub in sorted(p for p in directory.iterdir() if p.is_dir()):
            s=load(sub/"started.json");last=load(sub/"result.json")
            dfilename=next((p for p in (sub/"detail.json",sub/"recovered-detail.json") if p.is_file()),None)
            d=load(dfilename) if dfilename else {}
            tid=d.get("id")
            labels={item["label"] for item in (d.get("sessions") or []) if item.get("label")}
            if not labels and (sub/"response.json").exists():
                msg=(load(sub/"response.json").get("error") or {}).get("message","")
                labels=set(re.findall(r"(S2-[\w-]+)[\\/]meta\.json",msg))
            events=[]
            for lab in labels:
                source=runtime/"dsh"/lab/"events.jsonl"
                if not source.exists():continue
                for line in source.read_text(encoding="utf8").splitlines():
                    if "journal id mismatch" not in line:continue
                    e=json.loads(line)
                    if e.get("type")=="tool_result":
                        for fid,dbid in re.findall(r"journal id mismatch \(file=(\d+), db=(\d+)\)",str(e.get("result"))):
                            events.append({"file":int(fid),"db":int(dbid),"event":source.relative_to(runner).as_posix(),"call_id":e.get("callId")})
            file_errors=sum(dbbyid.get(r[0])!=r or seen[r[0]]!=1 for r in bytask[tid])
            requests.append({"request":s["idempotency_key"],"case":s["case_id"],"started_at":s["submitted_at"],"http":last.get("http"),"task_id":tid,"events":events,
                             "file_rows_for_task":len(bytask[tid]),"inconsistent_file_rows_for_task":file_errors})
        phase="isolated" if runtime!=runner/"runtime" else "shared"
        reports.append({"cell":directory.name,"runtime":str(runtime.relative_to(runner)),"phase":phase,"started_at":min(r["started_at"] for r in requests),"requests":requests,"tool_error_requests":sum(bool(r["events"]) for r in requests),
                        "mismatched_row_requests":sum(r["inconsistent_file_rows_for_task"]>0 for r in requests),
                        "runtime_consistent":files==dbrows if raw else None,
                        "runtime_file_rows":len(files),"runtime_db_rows":len(dbrows),"runtime_duplicate_file_ids":sum(v-1 for v in seen.values() if v>1)})
    shared_failed=False
    for r in sorted(reports,key=lambda v:v["started_at"]):
        err=bool(r["tool_error_requests"] or r["mismatched_row_requests"])
        if r["phase"]=="shared":
            r["starting_state"]="known_previous_error" if shared_failed else "no_previous_observed_error"
            shared_failed |=err
        else:r["starting_state"]="fresh"
    return reports
if __name__=="__main__":
    reports=cells();(root/"journal-audit.json").write_text(json.dumps(reports,ensure_ascii=False,indent=2),encoding="utf8")
    for r in reports:print(r["cell"],r["starting_state"],r["tool_error_requests"],r["mismatched_row_requests"])
