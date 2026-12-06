"""Pool individual requests only within declared holdout route/shape, excluding inter-cell idle time."""
import collections
import json
import math
import re
from pathlib import Path
from metrics import summarize
root=Path(__file__).resolve().parent
runner=root.parent/"runner"
def load(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def aggregate(appendix=False):
    groups=collections.defaultdict(list)
    journal={r["cell"]:r for r in load(root/"journal-audit.json")}
    for file in sorted((root/"audited").glob("*appendix12*.json" if appendix else "*hold*.json")):
        report=load(file); name=report["cell"]
        meta=load(runner/(name+".manifest.json"))
        if meta.get("split")!="holdout":continue
        if (runner/"isolated"/name/"tunnel-incident.json").is_file() or name=="iso-hold-r3-fixed-14-100-n20":continue
        conf=tuple(meta["config"]);shape="stagger" if meta.get("spread_s",0) else "burst"
        n=meta["n"]
        for typ in ("three_round_mix",shape):groups[(n,conf,typ)].append((meta,report,journal.get(name,{})))
    output=[]
    for (n,conf,shape),entries in sorted(groups.items()):
        allout=[o for _,r,_ in entries for o in r["outcomes"]]
        request_ids=[o["request_id"] for o in allout]
        if len(set(request_ids))!=len(request_ids):raise ValueError("Duplicate arrivals")
        wall=sum(r["metrics"]["wall_s"] for _,r,_ in entries)
        item={"n":n,"config":conf,"arrival_shape":shape,"cells":[r["cell"] for _,r,_ in entries],"total_n":len(allout),
              "distinct_inputs":len({o["case_id"] for o in allout}),"distinct_base_tasks":len({o["case_id"].split("-")[-1] for o in allout}),
              "audit_ok_cells":sum(a.get("runtime_consistent") is True for _,_,a in entries),"cell_count":len(entries),"active_wall_s":wall}
        for typ in ("server","client"):
            mapped=[{**o,"qualified":o["qualified"] or (typ=="server" and o.get("server_recovered_qualified",False)),
                     "ready_at":o.get("ready_at") if typ=="server" else o.get("client_visible_at")} for o in allout]
            stats=summarize(allout,mapped)
            for k,v in stats.items():
                if k not in {"qualified_per_hour","wall_s","n","unique_cases"}:item[typ+"_"+k]=v
            item[typ+"_per_hour"]=stats["qualified"]*3600/wall
        output.append(item)
    (root/("appendix12-comparison.json" if appendix else "holdout-comparison.json")).write_text(json.dumps(output,ensure_ascii=False,indent=2),encoding="utf-8")
    return output
if __name__=="__main__":print("grouped rows",len(aggregate()),"appendix rows",len(aggregate(True)))


