"""Export pending drafts or calculate edit metrics from a returned human review."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path
from rapidfuzz.distance import Levenshtein
ROOT=Path(__file__).resolve().parent
def read(path):return json.loads(path.read_text(encoding="utf-8-sig"))
def save(path,obj):path.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding="utf8")
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def build():
    for case in sorted((ROOT/"cases").glob("complete-*")):
        result=read(case/"result.json"); task=result["body"]["task_id"]
        response_path=case/"revision-response.json"
        latest=read(response_path) if response_path.exists() else result["body"]
        if latest.get("state")!="pending_review":continue
        dst=ROOT/"human-review"/case.name
        dst.mkdir(parents=True,exist_ok=True)
        for name in ("input.json","sources.json","workbench-input.png"):
            shutil.copyfile(case/name,dst/name)
        for rev,name in [(1,"first-draft.md"),(int(latest["revision"]),"submitted-draft.md")]:
            shutil.copyfile(ROOT/"runtime"/"artifacts"/task/f"r{rev:04}"/"draft.md",dst/name)
        rec={"case":case.name,"task_id":task,"submitted_revision":latest["revision"],"review_url":f"http://127.0.0.1:3189/task.html?id={task}","first_draft_sha256":digest(dst/"first-draft.md"),"submitted_sha256":digest(dst/"submitted-draft.md"),"reviewer":None,"decision":None,"decision_time":None,"business_review_id":None,"approval_rounds":None,"recognized_text_file":None}
        if not (dst/"return-form.json").exists():save(dst/"return-form.json",rec)
def measure():
    rows=[]
    for p in sorted((ROOT/"human-review").glob("*/return-form.json")):
        rec=read(p)
        row={"case":rec["case"],"status":"pending"}
        if rec.get("decision")=="approved" and all(rec.get(k) for k in ("reviewer","decision_time","business_review_id","approval_rounds","recognized_text_file")):
            initial=p.parent/"first-draft.md"
            approved=p.parent/rec["recognized_text_file"]
            if digest(initial)!=rec["first_draft_sha256"]:raise ValueError("initial draft hash changed")
            a=initial.read_text(encoding="utf-8-sig");b=approved.read_text(encoding="utf-8-sig")
            if not a.strip() or not b.strip():raise ValueError("two nonempty texts required")
            dist=Levenshtein.distance(a,b)
            row.update(status="reviewer_returned_for_verification",distance=dist,initial_chars=len(a),recognized_chars=len(b),edit_rate=dist/len(a),normalized_by_longer=dist/max(len(a),len(b)),approval_rounds=rec["approval_rounds"])
        rows.append(row)
    return rows
if __name__=="__main__":
    cli=argparse.ArgumentParser();cli.add_argument("--build",action="store_true");args=cli.parse_args()
    if args.build:build()
    print(json.dumps(measure(),ensure_ascii=False,indent=2))

