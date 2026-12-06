"""Assemble original source and all flagged paragraphs for independent review of D gate decisions."""
import json,sys,re
from pathlib import Path
from collections import Counter
p=Path(sys.argv[1])
rows=[json.loads(l) for l in (p/"ledger.jsonl").read_text(encoding="utf8").splitlines()]
out=[]
for r in rows:
 if not r.get("completed_wave") or "-D-" not in r["cell"] or not r.get("body_revision"):continue
 f=Path(r["path"]);df=f/"detail.json"
 if not df.is_file():continue
 t=json.loads(df.read_text(encoding="utf8"))["task"];h=t["head"]
 if h["revision"]!=r["body_revision"]:continue
 v=h["validation"]
 if v.get("ok"):continue
 e=t["input"]["elements"];refs=t["input"].get("references") or []
 source=[{"id":j["doc_id"],"title":j["title"],"sentences":[z for z in re.split(r"[。；\n]",j["text"]) if "交资料岗" in z]} for j in refs]
 draft=[z for z in re.split(r"[。；\n]",h["content"]) if re.search(r"报送|上报|提交|交.{0,4}资料岗",z)]
 issuefields=[i["field"] for i in v["issues"]]
 out.append({"wave":r["wave"],"case":r["case_id"],"revision":h["revision"],"session":h["dsh_session_id"],"issues":v["issues"],"source_sentences":source,"draft_clauses":draft,"suspected_authorized_handoff": "报送" in issuefields and any(j["sentences"] for j in source) and any("报送" in x and "资料岗" in x for x in draft),"detail":str(df)})
(p/"D-gate-review-packets.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf8")
print("D nonready DOM",len(out),"handoff candidates",sum(x["suspected_authorized_handoff"] for x in out))
