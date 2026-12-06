"""Fixed nearest ranks over every submitted request; report missing/censored ranks explicitly."""
import argparse,collections,json,math
from pathlib import Path
def rank(xs,pct):
 vals=sorted(float("inf") if x is None else x for x in xs)
 if not vals:return None
 value=vals[math.ceil(len(vals)*pct)-1]
 return value if math.isfinite(value) else None
def summarize(rows):
 g=collections.defaultdict(list)
 for row in rows:
  cell=Path(row["path"]).parents[1].name
  if row.get("submitted_ms") is not None:g[cell].append(row)
 summary={}
 for cell,rows in g.items():
  data={"n":len(rows),"first_display_r1":sum(r.get("first_screen_is_r1") is True for r in rows)}
  for kind in ("http","http_draft","backend","body","editable","ready"):
   vals=[r.get(kind+"_s") for r in rows];seen=[v for v in vals if v is not None]
   data[kind]={"visible":len(seen),"within_180":sum(v<=180 for v in seen),"all_p50":rank(vals,.5),"all_p95":rank(vals,.95),"observed_p50":rank(seen,.5),"observed_p95":rank(seen,.95)}
  summary[cell]=data
 return summary
if __name__=="__main__":
 ap=argparse.ArgumentParser();ap.add_argument("ledger",type=Path);ap.add_argument("output",type=Path);args=ap.parse_args()
 rows=list(map(json.loads,args.ledger.read_text(encoding="utf8").splitlines()))
 with args.output.open("x",encoding="utf8") as dest:json.dump(summarize(rows),dest,ensure_ascii=False,indent=2)
