"""Match only identical, fully completed scheduled waves across versions; preserve gaps and restarts."""
import argparse,collections,itertools,json
from pathlib import Path
from summarize import summarize
import hashlib
here=Path(__file__).resolve().parent
field=here.parents[1]/"field"
def load(p):return json.loads(p.read_text(encoding="utf8"))
def main(root,rows):
 plan=load(field/"manifest-v2.json")["blocks"];inventory=[];byslot={};byversion=collections.defaultdict(list)
 witnesses={str(Path(r["path"]).resolve()):r for r in rows}
 for w in plan:
  cell=f'{w["group"]}-{w["version"]}-{w["load"]}';wave=root/cell/w["id"]
  done=(wave/"end.json").is_file()
  for i,case in enumerate(w["cases"]):
   loc=wave/f"{i:02}-{case}";r=witnesses.get(str(loc.resolve()))
   status="not_started" if not (r and r.get("submitted_ms") is not None) else "completed_wave" if done else "incomplete_wave"
   inventory.append({"cell":cell,"wave":w["id"],"case":case,"status":status})
   if status!="completed_wave":continue
   if w["group"]=="main":
    key=(w["load"],w["round"],w["wave"],i,case)
    inp=load(loc/"input.json")
    encoded=json.dumps(inp,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()
    byslot.setdefault(key,{})[w["version"]]=(hashlib.sha256(encoded).hexdigest(),r)
   byversion[cell].append(r)
 comparisons={}
 for left,right in itertools.combinations("ABCD",2):
  for n in (5,20):
   common=[v for k,v in byslot.items() if k[0]==n and left in v and right in v and v[left][0]==v[right][0]]
   if not common:continue
   comparisons[f"{left}-{right}-{n}"]={"paired_n_per_version":len(common),"paired_metrics":summarize([v[c][1] for v in common for c in (left,right)])}
 return {"inventory":dict(collections.Counter(r["status"] for r in inventory)),"cells":{k:dict(v) for k,v in sorted({c:collections.Counter(i["status"] for i in inventory if i["cell"]==c) for c in {i["cell"] for i in inventory}}.items())},"completed_only":summarize([r for v in byversion.values() for r in v]),"paired":comparisons}
if __name__=="__main__":
 a=argparse.ArgumentParser();a.add_argument("capture",type=Path);a.add_argument("ledger",type=Path);a.add_argument("output",type=Path);args=a.parse_args()
 result=main(args.capture,list(map(json.loads,args.ledger.read_text(encoding="utf8").splitlines())))
 with args.output.open("x",encoding="utf8") as f:json.dump(result,f,ensure_ascii=False,indent=2)
