"""Pareto screen including genuine HTTP-visible and committed drafts, with all arrivals."""
import json
import math
from pathlib import Path
root=Path(__file__).resolve().parent
runner=root.parent/"runner"
def load(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def dominates(x,y):
    return all(a<=b for a,b in zip(x,y)) and any(a<b for a,b in zip(x,y))
def frontier(group):
    return [r for r in group if not any(dominates(s["axes"],r["axes"]) for s in group)]
def main():
    audits={r["cell"]:r for r in load(root/"journal-audit.json")}
    result={}
    for n in [5,20]:
        rows=[]
        for p in sorted((root/"audited").glob("iso-mix-*-n"+str(n)+".json")):
            item=load(p); cell=item["cell"]; m=item["metrics"]
            if (runner/"isolated"/cell/"tunnel-incident.json").is_file():continue
            if cell not in audits or audits[cell]["runtime_consistent"] is not True:continue
            meta=load(runner/(cell+".manifest.json"))
            if meta["split"]!="main" or meta.get("offset",0)!=0 or meta.get("spread_s",0)!=0:continue
            axes=[]
            for prefix in ("client_","server_"):
                axes.extend([-m[prefix+"qualified"],-m[prefix+"within_180s"],
                             m[prefix+"all_arrivals_p50_s"] if m[prefix+"all_arrivals_p50_s"] is not None else math.inf,
                             m[prefix+"all_arrivals_p95_s"] if m[prefix+"all_arrivals_p95_s"] is not None else math.inf,
                             -m[prefix+"qualified_per_hour"]])
            rows.append({"cell":cell,"config":meta["config"],"visible":m["client_qualified"],"within180":m["client_within_180s"],"server180":m["server_within_180s"],"axes":axes,
                         "http_p50":m["client_all_arrivals_p50_s"],"http_p95":m["client_all_arrivals_p95_s"],
                         "server_p50":m["server_all_arrivals_p50_s"],"server_p95":m["server_all_arrivals_p95_s"],"visible_hour":m["client_qualified_per_hour"]})
        if rows:
            gate=max((r["within180"],r["visible"],r["server180"]) for r in rows)
            best=[r for r in rows if (r["within180"],r["visible"],r["server180"])==gate]
            result[str(n)]={"complete_cells":len(rows),"all_nondominated":[r["cell"] for r in frontier(rows)],"highest_yield_nondominated":[r["cell"] for r in frontier(best)],"rows":[{k:v for k,v in r.items() if k!="axes"} for r in rows]}
    (root/"pareto.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    for n,r in result.items():print(n,r["complete_cells"],r["highest_yield_nondominated"])
if __name__=="__main__":main()

