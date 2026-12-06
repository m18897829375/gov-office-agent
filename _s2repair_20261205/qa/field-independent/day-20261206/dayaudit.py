from pathlib import Path
import json,datetime,collections,itertools,hashlib,sys
from contextlib import closing
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here.parent))
from audit import audit
from summarize import rank
from journals import run as journal
read=lambda p:json.loads(p.read_text(encoding="utf8"))
def stats(rows):
 out={"submitted":len(rows),"http_status":dict(collections.Counter(str(r.get("http")) for r in rows)),"first_r1":sum(r.get("first_screen_is_r1") is True for r in rows)}
 for kind in ("http","http_draft","body","editable","ready","backend"):
  vals=[r.get(kind+"_s") for r in rows];seen=[v for v in vals if v is not None]
  out[kind]={"observed":len(seen),"within_180":sum(v<=180 for v in seen),"all50":rank(vals,.5),"all95":rank(vals,.95),"seen50":rank(seen,.5),"seen95":rank(seen,.95)}
 return out
def main(day,out):
 out.mkdir(exist_ok=False);root=day/"live-results"; rows=audit(root);batches=collections.defaultdict(list);proofs={}
 for r in rows:
  p=Path(r["path"]);w=p.parent;cell=w.parent;binding=read(cell/"binding.json")
  e=[json.loads(l) for l in (p/"timeline.jsonl").read_text(encoding="utf8").splitlines() if l];response=next((s["response"] for s in e if s["kind"]=="http"),{})
  r.update(wave=w.name,cell=cell.name,completed_wave=(w/"end.json").is_file(),real_recovery=response.get("generation_status")=="interrupted",mock_verified=r.get("genuine_dsh") is True,
           binding_sha256=hashlib.sha256((cell/"binding.json").read_bytes()).hexdigest())
  if r["submitted_ms"] is not None:r["day"]=datetime.datetime.fromtimestamp(r["submitted_ms"]/1000,datetime.timezone(datetime.timedelta(hours=8))).date().isoformat()
  if r["completed_wave"]:batches[(cell.name,w.name)].append(r)
  proofs[cell.name]=binding
 (out/"ledger.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf8")
 (out/"wave-stats.json").write_text(json.dumps({w:stats(rs) for (_,w),rs in batches.items()},ensure_ascii=False,indent=2),encoding="utf8")
 (out/"bindings.json").write_text(json.dumps(proofs,ensure_ascii=False,indent=2),encoding="utf8")
 print(len(rows),len(batches),[(k[1],v["ready"]["observed"]) for k,v in [(k,stats(rs)) for k,rs in batches.items()]][-6:])
if __name__=="__main__":main(Path(sys.argv[1]),Path(sys.argv[2]))
