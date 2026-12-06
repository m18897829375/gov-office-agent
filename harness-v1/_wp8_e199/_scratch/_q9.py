import json
from pathlib import Path
base = Path(r"runs/e2e/e199-dsh/e199-dsh-01/dsh")
for d in sorted(base.iterdir()):
    if not d.name.startswith("S2"): continue
    rows = [json.loads(l) for l in (d/"events.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    for r in rows:
        if r.get("type")=="tool_call" and r.get("tool","").endswith(("draft_write","revision_revise")):
            inp=r.get("input") or {}
            print(d.name, r["tool"], "assemble=", inp.get("assemble"), "content_first=", str(inp.get("content"))[:30])
