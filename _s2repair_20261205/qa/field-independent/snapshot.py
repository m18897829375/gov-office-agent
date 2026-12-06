import json,sys,time
from pathlib import Path
from audit import audit
from paired import main as pairs
from journals import run as journal
p=Path(__file__).resolve().parent;root=p.parents[1]/"field/live-results"
dest=p/("snapshot-"+str(time.time_ns()));dest.mkdir()
rows=audit(root)
(dest/"ledger.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf8")
summary=pairs(root,rows)
for cell,counts in summary["cells"].items():
 if counts.get("completed_wave",0) and not counts.get("incomplete_wave",0):
  b=json.load(open(root/cell/"binding.json",encoding="utf8"));prep=json.load(open(Path(b["prepared"])/"prepared.json",encoding="utf8"))
  summary.setdefault("journal",{})[cell]=journal(Path(prep["runtime"]))
(dest/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding="utf8")
print(dest.name,summary["inventory"])
for c,v in summary["completed_only"].items():print(c,v["n"],v["body"]["visible"],v["editable"]["visible"],v["ready"]["visible"],v["backend"]["visible"],v["ready"]["all_p50"],v["ready"]["all_p95"])
