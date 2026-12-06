import json
from pathlib import Path
root = Path(r"C:\Users\ASUS\Desktop\agent开发项目\harness-v1\dsh\dsh-home\sessions")
cands = list(root.rglob("session-54103520*/session.v4.jsonl"))
print("cands", cands)
p = cands[0]
rows = [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]
print("rows", len(rows))
for i, r in enumerate(rows):
    s = json.dumps(r, ensure_ascii=False)
    if "biz_draft_write" in s:
        print("==== row", i, "keys", list(r.keys()), "len", len(s))
        print(s[:1500])
