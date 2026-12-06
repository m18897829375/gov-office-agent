import json
from pathlib import Path
from observe import ROOT,read,save
rows=read(ROOT/"reconciled.json")
content=read(ROOT/"paired-content-review.json")
for r in rows:
 c=r["case"]
 if c=="blind-01":
    review=ROOT.parent/"s2-first-draft-20261204-independent-audit/candidate-A-blind-01.json"
    assert review.is_file()
    r["content_pass"]=read(review)["content_ok"]
    r["content_record"]=str(review)
 else:
    f=content[c]
    r["content_pass"]=bool(f["basis"] and f["required_action"] and f["facts"])
    r["content_record"]="paired-content-review.json"
 r["strict_pass"]=r["first_pass_before_content_review"] and r["content_pass"]
save(ROOT/"adjudicated.json",rows)
baseline=read(ROOT/"historical-r1-baseline.json")
hist_pass=sum(bool(row["pending_review"] and row["pending_review"]["revision"]==1 and row["displayed_revision"]==1 and row["initial_wall_s"]<=180 and row["format"]>=0.95 and row["elements"]>=0.90 and row["case"]=="complete-01") for row in baseline)
agg={"historical_paired":{"n":len(baseline),"strict":hist_pass},"candidate_A_paired":{"n":3,"strict":sum(r["strict_pass"] for r in rows if r["case"].startswith("complete"))},"candidate_A_holdout_observed":{"n":1,"strict":sum(r["strict_pass"] for r in rows if r["case"].startswith("blind"))},"candidate_A_original_holdout_coverage":{"planned":6,"attempted":1,"unattempted":5}}
save(ROOT/"summary.json",agg)
print(agg)
