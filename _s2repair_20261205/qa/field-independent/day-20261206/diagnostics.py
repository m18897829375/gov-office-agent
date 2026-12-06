"""Report each source-sufficiency stratum. A visible draft alone is not a review approval."""
from pathlib import Path
import json,collections,sys
from dayaudit import stats
here=Path(__file__).resolve().parent; area=here.parents[2];m={r["id"]:r for r in json.loads((area/"field/materials-v2.json").read_text(encoding="utf8"))}
def build(p):
 rows=[json.loads(l) for l in (p/"ledger.jsonl").read_text(encoding="utf8").splitlines()]
 cohorts=collections.defaultdict(list)
 for r in rows:
  if not r.get("completed_wave") or not r["cell"].startswith("diagnostic-"):continue
  inp=m[r["case_id"]];cohorts[(r["cell"],inp["stratum"],inp["sufficient"])].append(r)
 result=[]
 for (cell,stratum,suff),rs in cohorts.items():
  brief=stats(rs)
  result.append({"cell":cell,"stratum":stratum,"source_sufficient":suff,"n":len(rs),"http_status":brief["http_status"],"front_body":brief["body"]["observed"],"front_editable":brief["editable"]["observed"],"front_ready":brief["ready"]["observed"],"backend_ready":brief["backend"]["observed"],"cases":[r["case_id"] for r in rs]})
 (p/"diagnostics.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":build(Path(sys.argv[1]))
