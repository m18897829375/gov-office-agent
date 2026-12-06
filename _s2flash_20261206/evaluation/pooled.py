"""Aggregate recorded first-body/ready timing from case rows, preserving all attempts."""
from pathlib import Path
from argparse import ArgumentParser
import json
import review

def metrics(values):
    observed=[v for v in values if v is not None]
    return {**{name:[review.quant(vals,.5),review.quant(vals,.95)] for name,vals in (("all_p50_p95",values),("observed_p50_p95",observed))},
            "n":len(values),"observed":len(observed),"within180":sum(v<=180 for v in observed)}
def aggregate(rows):
    out=[]
    for level in [None,5,20]:
        for truth in [None,True,False]:
            filtered=[r for r in rows if (level is None or r["load"]==level) and (truth is None or r["sufficient"]==truth)]
            if not filtered:continue
            out.append(dict(load=level,sufficient=truth,n=len(filtered),
                pending=sum(r["same_pending"] for r in filtered),actual_submits=sum(sum(a[2]=="submit" for a in r["actions"]) for r in filtered),
                **{k:metrics([r[k] for r in filtered]) for k in ("visible","body","editable","ready")}))
    return out
if __name__=="__main__":
    p=ArgumentParser();p.add_argument("dest",type=Path);p.add_argument("native_files",nargs="+",type=Path)
    a=p.parse_args()
    truth=review.read(review.SEALED/"truth.json")
    rows=[dict(r,sufficient=truth[r["case"]]["sufficient"]) for f in a.native_files for r in review.read(f)["rows"]]
    report=aggregate(rows)
    review.write(a.dest,report)
    print(json.dumps(report[0],ensure_ascii=False))
