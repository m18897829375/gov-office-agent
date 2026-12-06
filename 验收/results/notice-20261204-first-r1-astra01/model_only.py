"""Supplementary model-only scores for first attempted write, before deterministic assembly."""
import hashlib,json
from observe import ROOT,read,save
from baseline import metric
out=[]
for row in read(ROOT/"reconciled.json"):
    case=ROOT/"cases"/row["case"]
    calls=[]
    task=row.get("task")
    if task:
        for p in sorted((ROOT/"runtime/dsh").glob("*/meta.json")):
            m=read(p)
            if m.get("business_task_id")!=task:continue
            events=[json.loads(l) for l in (p.parent/"events.jsonl").read_text(encoding="utf8").splitlines() if l.strip()]
            results={e.get("callId"):e for e in events if e["type"]=="tool_result"}
            for e in events:
                if e.get("type")=="tool_call" and e.get("tool","").endswith("biz_draft_write"):
                    raw=e.get("input",{}).get("content")
                    if not isinstance(raw,str): continue
                    calls.append({"content":raw,"session_id":m.get("session_id"),"call_id":e.get("callId"),"tool_status":results.get(e.get("callId"),{}).get("status")})
    if not calls:
        out.append({"case":row["case"],"attempted_write":False})
        continue
    first=calls[0]; raw=first.pop("content")
    (case/"first-model-write.md").write_bytes(raw.encode("utf8"))
    out.append({"case":row["case"],"attempted_write":True,"write_calls":len(calls),**first,"sha256":hashlib.sha256(raw.encode()).hexdigest(),**metric(raw,read(case/"input.json"))})
save(ROOT/"pre-assembly-scores.json",out)
