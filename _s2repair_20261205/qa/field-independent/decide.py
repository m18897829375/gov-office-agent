import json
from collections import defaultdict
def decide(folder,flags):
 data=json.loads((folder/"packets.json").read_text(encoding="utf8"));records=[]
 for r in data:
  inp=r["input"];draft=r["first_screen_draft"];base=inp["references"][0];facts=base["text"];el=inp["elements"]
  flag=flags.get(r["id"])
  assert not flag or flag[0] in draft,(r["id"],flag)
  missing_deadline=bool(draft and el["deadline"] not in draft)
  missing_basis=bool(draft and any(x not in draft for x in el["basis"]))
  records.append({"id":r["id"],"available":bool(draft),"source_quote":facts,"required_basis":el["basis"],"missing_exact_deadline":missing_deadline,"missing_exact_basis":missing_basis,"draft_quote":flag[0] if flag else None,"reason":flag[1] if flag else None,"verified_substantive_issue":bool(flag) or missing_deadline or missing_basis})
 (folder/"decisions.json").write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding="utf8")
 keys={r["id"]:r for r in json.loads((folder/"key.json").read_text(encoding="utf8"))};groups=defaultdict(list)
 for r in records:groups[keys[r["id"]]["version"]].append(r)
 out={k:{"sampled":len(v),"observed":sum(x["available"] for x in v),"with_substantive_issue":sum(x["verified_substantive_issue"] for x in v if x["available"]),"extra_or_contradictory_claim":sum(bool(x["reason"]) for x in v),"missing_exact_deadline":sum(x["missing_exact_deadline"] for x in v),"missing_exact_basis":sum(x["missing_exact_basis"] for x in v)} for k,v in groups.items()}
 (folder/"counts.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf8");print(out)
