"""Evaluate actual public-case artifacts with the frozen repository scorer, never send gold upstream."""
import json
import sys
from pathlib import Path
root=Path(__file__).resolve().parent
repo=root.parents[1]
sys.path.insert(0,str(repo/"s3-eval"))
from score_s2_eval_v2 import score_one
def load(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def main():
    rows=[json.loads(l) for l in (repo/"s3-eval/s2-eval-set-v1.2.jsonl").read_text(encoding="utf-8-sig").splitlines()]
    items={r["id"]:r for r in rows}
    out=[]
    for file in sorted((root/"audited").glob("iso-public*.json")):
        report=load(file)
        for o in report["outcomes"]:
            path=root.parent/o["evidence"]
            original=items[o["case_id"]]
            det=next((load(path/f) for f in ("detail.json","recovered-detail.json") if (path/f).is_file()),{})
            key={"case":o["case_id"],"request":o["request_id"],"cell":report["cell"],"source_file_count":len(original["input"]["documents"]),"http":o["http"],"workbench_ready":o["qualified"],"evidence":o["evidence"]}
            if (det.get("head") or {}).get("content"):
                head=det["head"]; s=score_one(original,head["content"])
                key.update(version=head["revision"],scope="last_returned_draft_diagnostic",
                           **{f:s.get(f) for f in ("r_elem","r_elem_denominator","r_struct","r_cite","r_num","r_num_strict","num_bad_strict","hard_check_pass","forbidden_violations","time_travel","title_body_mismatch")})
            out.append(key)
    (root/"public-offline-grades.jsonl").write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in out),encoding="utf-8")
    print("public submissions",len(out),"with draft",sum("version" in r for r in out))
if __name__=="__main__":main()
