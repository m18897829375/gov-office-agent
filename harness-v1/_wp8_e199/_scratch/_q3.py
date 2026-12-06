import json
from pathlib import Path
p = next(Path(r"C:\Users\ASUS\Desktop\agent开发项目\harness-v1\dsh\dsh-home\sessions").rglob("session-54103520*/session.v4.jsonl"))
rows = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
for i, r in enumerate(rows):
    if r.get("type") == "tool/result":
        d = r.get("data", {})
        print(i, d.get("callId"), str(d.get("result") or d.get("output") or d)[:220].replace("\n", " "))
    if r.get("type") == "function/call":
        pass
