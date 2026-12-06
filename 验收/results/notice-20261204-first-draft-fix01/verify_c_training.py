import hashlib,json,sys
from pathlib import Path
out=Path(__file__).resolve().parent
root=out.parents[2];sys.path.insert(0,str(root/"harness-v1"))
from scenarios.validators import validate_s2
run=out.parent/"notice-20261204-first-r1-astra02"
case=json.loads((run/"cases/complete-03/input.json").read_text(encoding="utf8"))
before=(run/"runtime/artifacts/task-0003/r0001/draft.md").read_text(encoding="utf8")
result=validate_s2(case,before,assemble=True,date_cn="",model_raw=before,request_id="training-b03")
assert "加强工作人员培训" in before
assert result["draft_md"] == before.strip().replace("加强工作人员培训，","")
assert result["validation"]["ok"]
readonly=validate_s2(case,before,assemble=False,date_cn="",model_raw=before,request_id="check-b03")
assert not readonly["validation"]["ok"] and readonly["draft_md"] == before.strip()
print(json.dumps({"scope":"disclosed B complete-03 artifact; deterministic repair only",
 "input_sha256":hashlib.sha256((run/"cases/complete-03/input.json").read_bytes()).hexdigest(),
 "old_r1_sha256":hashlib.sha256((run/"runtime/artifacts/task-0003/r0001/draft.md").read_bytes()).hexdigest(),
 "sole_removed_span":"加强工作人员培训，","remaining_text_equal":True,
 "read_only_issues":readonly["validation"]["issues"],"assembled_validation":result["validation"]},ensure_ascii=False,indent=2))
