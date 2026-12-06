"""Subgroup: first native interrupted recovery seen via the normal browser; keep fallback out of success."""
import json,sys
from pathlib import Path
from datetime import datetime
p=Path(sys.argv[1]);rows=[json.loads(l) for l in (p/"ledger.jsonl").read_text(encoding="utf8").splitlines()]
out=[]
for r in rows:
 if not r.get("real_recovery"):continue
 directory=Path(r["path"]);detailp=directory/"detail.json"
 events=[json.loads(l) for l in (directory/"timeline.jsonl").read_text(encoding="utf8").splitlines() if l]
 first=lambda kind:next((e for e in events if e["kind"]==kind),{})
 res=first("http")["response"];task=(json.loads(detailp.read_text(encoding="utf8")).get("task",{}) if detailp.is_file() else {})
 out.append({"case":r["case_id"],"runtime_binding_sha256":r["binding_sha256"],"task_id":r["task_id"],"original_error_code":(res.get("generation_error") or {}).get("code"),
             "returned_revision":res.get("revision"),"normal_dom_revision":r.get("body_revision"),"normal_editable_s":r.get("editable_s"),"normal_ready_s":r.get("ready_s"),"evidenced_versions":r["evidenced_versions"],
             "durable_warning":task.get("interrupted_creation"),"original_state":res.get("state"),"response_review_id":res.get("review_id"),
             "durable_warning_and_original_revision":bool(task.get("interrupted_creation") and task["interrupted_creation"].get("revision")==res.get("revision")==r.get("body_revision")),
             "capture":str(directory)})
(p/"recoveries.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf8");print(len(out))
