"""HTTP full-response format and element evidence. Missing output scores zero against supplied slots."""
import json,collections
from pathlib import Path
root=Path(__file__).resolve().parent
def load(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def main():
 groups={}
 for file in sorted(list((root/"audited").glob("*hold*.json"))+list((root/"audited").glob("*appendix12*.json"))):
  r=load(file);cell=r["cell"]
  if cell=="iso-hold-r3-fixed-14-100-n20":continue
  meta=load(root.parent/"runner"/(cell+".manifest.json"))
  key=str((meta["n"],meta["config"]))
  s=groups.setdefault(key,collections.Counter())
  for o in r["outcomes"]:
   p=root.parent/o["evidence"];e=load(p/"request.json")["input"]["elements"]
   fields={k for k in ("issuing_agency","main_recipient","subject","basis","deadline","contact") if e.get(k)}
   s["submissions"]+=1;s["supplied_slots"]+=len(fields)
   if o["http"]!=201:continue
   d=load(p/"response.json"); output=d.get("output") or {}
   s["returned_drafts"]+=int(bool(output.get("draft_md")))
   s["format_ok"]+=int((output.get("format_check") or {}).get("ok") is True)
   s["matched_slots"]+=len({a["name"] for a in output.get("elements_table",[]) if a.get("in_text") is True}&fields)
 (root/"holdout-engineering-quality.json").write_text(json.dumps(groups,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":main()

