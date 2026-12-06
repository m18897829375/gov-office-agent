"""Post-run sensitivity check. Keep pre-registered legacy scores separate from per-item product evidence."""
import json,sqlite3
from observe import ROOT,read,save
db=sqlite3.connect((ROOT/"runtime/review.db").as_uri()+"?mode=ro",uri=True)
out=[]
for r in read(ROOT/"reconciled.json"):
    rev=db.execute("select output_json from revisions where task_id=? and revision=1",(r.get("task"),)).fetchone()
    fields=[] if not rev else json.loads(rev[0]).get("elements_table",[])
    all_values=[{"name":f.get("name"),"value":f.get("value"),"in_text":bool(f.get("in_text"))} for f in fields]
    per_item=sum(q["in_text"] for q in all_values)/len(all_values) if all_values else None
    sf=bool(r["form_request_matches"] and r["first_http"]==201 and r["visible_revision"]==r["observed_review_revision"]==1 and r["observed_state"]=="pending_review" and r["visible_sha256"]==r.get("r1_sha256") and r.get("visible_s",9999)<=180 and r.get("format")==1 and per_item is not None and per_item>=.90 and r.get("r1_validation") and r.get("r1_session"))
    out.append({"case":r["case"],"legacy_elements":r.get("elements"),"product_elements":per_item,"fields":all_values,"legacy_technical_gate":r["first_pass_before_content_review"],"product_per_item_technical_gate":sf})
save(ROOT/"element-comparison.json",out)
