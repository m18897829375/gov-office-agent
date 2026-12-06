from pathlib import Path
import json,collections,hashlib,sys
from dayaudit import stats
here=Path(__file__).resolve().parent
field=here.parents[2]/"field/day-20261206-39924"
def main(snapshot):
 plan=json.loads((field/"plan.json").read_text(encoding="utf8"));bywave={b["id"]:b for b in plan["blocks"]}
 rows=[json.loads(l) for l in (snapshot/"ledger.jsonl").read_text(encoding="utf8").splitlines()]
 pairs=collections.defaultdict(lambda:collections.defaultdict(dict))
 for r in rows:
  if not r.get("completed_wave") or r.get("submitted_ms") is None:continue
  b=bywave[r["wave"]]
  if b["group"] not in ("main","bridge","diagnostic"):continue
  key=("diagnostic" if b["group"]=="diagnostic" else "main",b["load"],b["round"],b["wave"],b.get("offset_s"))
  case=r["case_id"]; inp=json.loads((Path(r["path"])/"input.json").read_text(encoding="utf8"));h=hashlib.sha256(json.dumps(inp,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
  if case in pairs[key][b["version"]]:raise ValueError("duplicate scheduled input")
  pairs[key][b["version"]][case]=(h,r)
 groups=collections.defaultdict(lambda:collections.defaultdict(list));status=[]
 for key,vm in pairs.items():
  common=set.intersection(*[set(v) for v in vm.values()]);m=sorted(vm)
  for case in common:assert len({vm[v][case][0] for v in m})==1
  status.append({"stratum":key,"versions":m,"n":len(common)})
  if set(m)!=set("ABCD"):continue
  for v in m:groups[(key[0],key[1])][v].extend(vm[v][case][1] for case in sorted(common))
 obj={"arrival":"same 39924 day, grouped by exact input, round, wave, offset; bridge only for main r2 20","coverage":status,"four_way":{f"{group}-{n}":{v:stats(rs) for v,rs in vm.items()} for (group,n),vm in groups.items()}}
 (snapshot/"same-day-pairs.json").write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":main(Path(sys.argv[1]))
