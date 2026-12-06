import json,sys,statistics
from pathlib import Path
from collections import defaultdict
from dayaudit import stats
here=Path(__file__).resolve().parent
oldledger=here.parent/"snapshot-1796478813999438400"/"ledger.jsonl"
def loadrows(p):return [json.loads(l) for l in p.read_text(encoding="utf8").splitlines() if l]
def group(rows,key):
 g=defaultdict(dict)
 for r in rows:
  path=Path(r["path"]);g[key(r,path)][r.get("case_id") or path.name.split("-",1)[1]]=r
 return g
def delta(a,b):
 common=sorted(a.keys()&b.keys())
 assert a.keys()==b.keys()
 for case in common:
  assert json.loads((Path(a[case]["path"])/"input.json").read_text(encoding="utf8"))==json.loads((Path(b[case]["path"])/"input.json").read_text(encoding="utf8"))
 return {k:{"both":len(d),"median_today_minus_yesterday_s":statistics.median(d) if d else None,"median_abs_s":statistics.median(map(abs,d)) if d else None} for k in ("ready_s","body_s","backend_s") for d in [[b[c][k]-a[c][k] for c in common if b[c].get(k) is not None and a[c].get(k) is not None]]}
def write(snapshot):
 orig=group(loadrows(oldledger),lambda r,p:p.parent.name)
 new=group([r for r in loadrows(snapshot/"ledger.jsonl") if r.get("completed_wave")],lambda r,p:p.parent.name)
 report={}
 for name,rr in new.items():
  if name.startswith("calibration-A-5"):old="aa-A-5-0-0"
  elif name.startswith("bridge-"):old=name.replace("bridge-","main-",1)
  else:continue
  if old not in orig:continue
  a=orig[old]; report[name]={"yesterday_wave":old,"yesterday":stats(list(a.values())),"today":stats(list(rr.values())),"paired":delta(a,rr)}
 (snapshot/"bridges.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":write(Path(sys.argv[1]))
