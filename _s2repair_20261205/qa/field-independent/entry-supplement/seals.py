import json,hashlib,pathlib
from pathlib import Path
here=Path(__file__).resolve().parent;area=here.parents[2];base=area/"entryfix-20261206";field=area/"field/post-entry";plan=field/"pre-registration-v2.json"
read=lambda p:json.loads(p.read_text(encoding="utf8"))
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
def verify():
 g=read(field/"release-v2.json");p=read(plan);report={"plan":sha(plan),"materials":sha(area/"field/materials-v2.json"),"cases":p["case_ids"],"max":p["maximum_submissions"],"candidates":{}}
 assert report["plan"]==g["plan_sha256"] and report["materials"]==p["materials_sha256"] and sha(Path(g["qa_proof"]))==g["qa_proof_sha256"]
 for name,tag in [("C-entry","C"),("D-entry","D"),("D-debug4","D-debug4")]:
  f=base/"qa"/tag/"sha256.json";files=read(f);assert sha(f)==g["candidate_sha256"][name]
  assert all(sha(base/name/rel)==h for rel,h in files.items())
  r=read(Path(g["qa_proof"]))["runs"][name]
  report["candidates"][name]={"sha":sha(f),"verified_files":len(files),"qa":r}
 (here/"seals.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":verify()
