import json
from pathlib import Path
from metrics import summarize
p=Path(__file__).resolve().parent
def load(f):return json.loads(f.read_text(encoding="utf8"))
def main():
 rows=[]
 for group in (p.parent/"runner/isolated").glob("continuous-*"):
  flag=group/"complete.json"
  if not flag.exists():continue
  done=load(flag);cells=[p/"audited"/(c+".json") for c in done["labels"]]
  if not all(x.is_file() for x in cells):continue
  sets=[load(x)["outcomes"] for x in cells]
  for name,items in [("first_five",sets[0]),("initial_twenty",sets[0]+sets[1]),("last_five",sets[2]),("all25",sum(sets,[]))]:
   modes={}
   for mode in ["server","client"]:
    xs=[{**o,"qualified":o["qualified"] or (mode=="server" and o.get("server_recovered_qualified",False)),"ready_at":o.get("ready_at") if mode=="server" else o.get("client_visible_at")} for o in items]
    modes[mode]=summarize(items,xs)
   rows.append({"run":group.name,"phase":name,"config":done["config"],"max_active":done["max_external_active"],"integrity":done["integrity"]["matches"],**modes})
 (p/"transition-comparison.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":main()
