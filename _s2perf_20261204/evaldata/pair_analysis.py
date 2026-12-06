import json,math,statistics
from pathlib import Path
from datetime import datetime
from metrics import summarize
p=Path(__file__).resolve().parent
def load(f):return json.loads(f.read_text(encoding="utf8"))
def main():
 groups={}; audits={r["cell"]:r for r in load(p/"journal-audit.json")}
 for f in (p/"audited").glob("*.json"):
  j=load(f);os=j["outcomes"]
  if not os or not os[0]["case_id"].startswith(("ab1-","ab2-")):continue
  meta=load(p.parent/"runner"/(j["cell"]+".manifest.json"))
  groups[(os[0]["case_id"][:3],meta["config"][1])]=j
 results={}
 for g in ("ab1","ab2","combined"):
  sets=[g] if g!="combined" else ["ab1","ab2"]
  if any((s,c) not in groups for s in sets for c in (12,14)):continue
  data={}
  mapped={}
  for cap in (12,14):
   reports=[groups[(s,cap)] for s in sets];os=[o for r in reports for o in r["outcomes"]];mapped[cap]={o["case_id"]:o for o in os}
   windows=sum(r["metrics"]["wall_s"] for r in reports);vals={}
   for mode in ("server","client"):
    vals[mode]=summarize(os,[{**o,"qualified":o["qualified"] or (mode=="server" and o.get("server_recovered_qualified",False)),"ready_at":o.get("ready_at") if mode=="server" else o.get("client_visible_at")} for o in os])
    vals[mode]["qualified_per_hour"]=vals[mode]["qualified"]*3600/windows;vals[mode]["wall_s"]=windows
   vals["journal"]=[audits[r["cell"]]["runtime_consistent"] for r in reports];data[cap]=vals
  assert mapped[12].keys()==mapped[14].keys()
  common=[];discord=[0,0]
  for k,left in mapped[12].items():
   right=mapped[14][k]
   if left["qualified"] and right["qualified"]:
    elapsed=lambda r:(datetime.fromisoformat(r["client_visible_at"])-datetime.fromisoformat(r["submitted_at"])).total_seconds()
    common.append(elapsed(left)-elapsed(right))
   elif left["qualified"]:discord[0]+=1
   elif right["qualified"]:discord[1]+=1
  common.sort();n=len(common);k=next((i-1 for i in range(1,(n+1)//2+1) if 2*sum(math.comb(n,h) for h in range(i))/2**n>.05),max(0,n//2-1))
  results[g]={"groups":data,"both_visible":n,"only12_only14":discord,"median_client_delta_12_minus_14_s":statistics.median(common) if common else None,"descriptive_distribution_free_median_interval":[common[k-1],common[-k]] if k>=1 else None,"caveat":"同批请求相互影响，仅对共同可见请求作条件性描述，同一负载形态只执行一对批次"}
 (p/"independent-pairs.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":main()
