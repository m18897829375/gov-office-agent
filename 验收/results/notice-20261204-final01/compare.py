"""Pair by immutable input hash; never compare a repaired task with the first-pass head."""
import hashlib
import json
from pathlib import Path
import statistics
root=Path(__file__).resolve().parent
base=root.parent/"notice-20261204-run01"
def read(p):return json.loads(p.read_text(encoding="utf8"))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2),encoding="utf8")
original={r["case"]:r for r in read(base/"measured-cases.json")}
after={r["case"]:r for r in read(root/"measured-cases.json")}
pairs=[]
for key,a in after.items():
    b=original[key]
    assert sha(root/"cases"/key/"input.json")==sha(base/"cases"/key/"input.json")
    def small(r):return {"http":r["http"],"state":r["state"],"validator":r["initial_validation"],"format":r["delivered"]["format"],"elements":r["delivered"]["elements"],"deadline_flags":r["delivered"]["explicit_unsupported_deadlines"],"wall_s":r["wall_s"]}
    pairs.append({"case":key,"input_sha256":sha(root/"cases"/key/"input.json"),"cohort":a["cohort"],"before":small(b),"after":small(a)})
save(root/"paired-results.json",pairs)
summary={}
for c in ("all","historical","new"):
    subset=[p for p in pairs if c=="all" or p["cohort"]==c]
    if not subset:continue
    out={}
    for side in ("before","after"):
        xs=[p[side] for p in subset]; times=sorted(x["wall_s"] for x in xs)
        out[side]={"n":len(xs),"http_success":sum(x["http"]==201 for x in xs),"validation_success":sum(x["validator"] for x in xs),"format":statistics.mean(x["format"] for x in xs),"elements":statistics.mean(x["elements"] for x in xs),"unsupported_deadlines":sum(bool(x["deadline_flags"]) for x in xs),"http_latency_p50_s":statistics.median(times),"http_latency_p95_nearest_rank_s":times[-(len(times)//20+1)],"elapsed_le_180":sum(t<=180 for t in times)}
    summary[c]=out
save(root/"paired-summary.json",summary)
print(json.dumps(summary["all"],ensure_ascii=False))

