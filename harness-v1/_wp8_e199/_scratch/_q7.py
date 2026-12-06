import json
from pathlib import Path
base = Path(r"runs/e2e/e199-dsh/e199-dsh-01/dsh")
for d in sorted(base.iterdir()):
    if not d.name.startswith("S3"): continue
    ev = d/"events.jsonl"
    rows = [json.loads(l) for l in ev.read_text(encoding="utf-8").splitlines() if l.strip()] if ev.is_file() else []
    print("---", d.name, "events", len(rows))
    for r in rows:
        if r.get("type")=="tool_call":
            inp = r.get("input") or {}
            print("   call", r.get("tool"), "| keys:", sorted(inp.keys()), "| output:", type(inp.get("output")).__name__, "| assemble:", inp.get("assemble"))
        if r.get("type")=="tool_result" and r.get("status")=="error":
            print("   ERR", str(r.get("result"))[:300])
