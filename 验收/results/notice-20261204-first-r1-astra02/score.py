"""Measure stored treatment versions, technical gate, and separately supplied content adjudications."""
import json
import sqlite3
from observe import ROOT,read,save
cases=read(ROOT/"reconciled.json")
paired=read(ROOT/"paired-content-review.json")
reviews=ROOT.parent/"s2-first-draft-20261204-independent-audit"
comparison={r["case"]:r for r in read(ROOT/"element-comparison.json")}
out=[]
for row in cases:
    name=row["case"]
    if name.startswith("complete-"):
        review=paired[name]
        quality=bool(review.get("basis") and review.get("required_action") and review.get("facts"))
    else:
        path=reviews/("candidate-B-"+name+".json")
        data=read(path)
        review={"path":str(path),"content_ok":data["content_ok"],"judgment":data.get("judgment")}
        quality=bool(data["content_ok"])
    out.append({**row,"content_pass":quality,"content_adjudication":review,"strict_pass":bool(quality and row["first_pass_before_content_review"]),"per_item_pass":bool(quality and comparison[name]["product_per_item_technical_gate"])})
save(ROOT/"adjudicated.json",out)
sets={"paired":["complete-01","complete-02","complete-03"],"previously_attempted":["blind-01"],"fresh_original":["blind-02","blind-03","blind-04","blind-05","blind-06"],"fresh_supplement":["blind-07"],"fresh_total":[f"blind-{i:02}" for i in range(2,8)],"B_all_product_tasks":[r["case"] for r in out]}
agg={}
for k,ns in sets.items():
 selected=[r for r in out if r["case"] in ns]
 assert len(selected)==len(ns)
 agg[k]={"n":len(ns),"strict":sum(r["strict_pass"] for r in selected),"per_item_final":sum(r["per_item_pass"] for r in selected),"per_item_technical":sum(comparison[r["case"]]["product_per_item_technical_gate"] for r in selected),"technical":sum(r["first_pass_before_content_review"] for r in selected),"content":sum(r["content_pass"] for r in selected),"http_201":sum(r["first_http"]==201 for r in selected),"visible_r1":sum(r["visible_revision"]==1 for r in selected),"committed":sum(r.get("revisions",0)>0 for r in selected)}
db=sqlite3.connect((ROOT/"runtime/review.db").as_uri()+"?mode=ro",uri=True)
agg["human"]={"decisions":db.execute("select count(*) from reviews where state_after in ('approved','rejected')").fetchone()[0],"finals":db.execute("select count(*) from review_tasks where final_revision is not null").fetchone()[0],"edit_rate":None,"approval_rounds":None}
save(ROOT/"summary.json",agg)
print(json.dumps(agg,ensure_ascii=False))
