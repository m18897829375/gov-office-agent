"""Freeze manual review sampling within completed paired main waves before unblinding."""
import argparse,hashlib,json
from collections import defaultdict
from pathlib import Path
def load(f):return json.loads(f.read_text(encoding="utf8"))
def sha(s):return hashlib.sha256(s.encode()).hexdigest()
def export(ledger,dst,versions,loadsize):
 rows=defaultdict(dict)
 for line in ledger.read_text(encoding="utf8").splitlines():
  row=json.loads(line);case=Path(row["path"]);cell=case.parents[1].name
  group,ver,n=cell.rsplit("-",2)
  if group not in ("main","bridge") or int(n)!=loadsize or ver not in versions or not (case.parent/"end.json").is_file():continue
  i=case.name.split("-",1)[1];wave=case.parent.name.rsplit("-",2)[1:]
  if wave[0] != "1":continue
  rows[(tuple(wave),i)][ver]=case
 candidates=defaultdict(list)
 for (wave,i),v in rows.items():
  if set(v)!=set(versions):continue
  ins=[load(f/"input.json") for f in v.values()]
  if any(x!=ins[0] for x in ins):continue
  candidates[ins[0]["doc_type"]].append((sha("field-blind-v1:"+i),i,v))
 packets=[];keys=[]
 for group in candidates.values():
  for _,i,versions_to_case in sorted(group,key=lambda s:s[0])[:2]:
   for v,f in versions_to_case.items():
    blind=sha("first-body-v1:"+str(f))[:16];events=[json.loads(l) for l in (f/"timeline.jsonl").read_text(encoding="utf8").splitlines()]
    first=next((e for e in events if e["kind"]=="body"),{})
    packets.append({"id":blind,"input":load(f/"input.json"),"first_screen_draft":first.get("body")})
    keys.append({"id":blind,"case":i,"version":v,"path":str(f),"rev":first.get("rev")})
 dst.mkdir(exist_ok=False)
 for name,data in [("packets",sorted(packets,key=lambda p:p["id"])),("key",keys)]:
  (dst/(name+".json")).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":
 a=argparse.ArgumentParser();a.add_argument("ledger",type=Path);a.add_argument("dst",type=Path);a.add_argument("versions");a.add_argument("load",type=int);x=a.parse_args();export(x.ledger,x.dst,x.versions,x.load)

