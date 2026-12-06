"""Replay only the three disclosed training bodies with the frozen deterministic assembler."""
import hashlib
import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[2]
sys.path.insert(0,str(ROOT/"harness-v1"))
from scenarios.validators import validate_s2

rows = []
for i in range(1,4):
    case = OUT.parent / "notice-20261204-complete01" / "cases" / f"complete-{i:02}"
    data = json.loads((case/"input.json").read_text(encoding="utf8"))
    original = (case/"model-before-assembly.md").read_text(encoding="utf8").strip()
    previous = (case/"displayed-initial.md").read_text(encoding="utf8").strip()
    result = validate_s2(data, original, assemble=True, date_cn="二〇二六年十二月四日",
                         model_raw=original, request_id=f"training-replay-{i}")
    draft = result["draft_md"]
    cite = "《窗口服务演练任务单》"
    assert draft.count(cite) == 1
    assert result["validation"]["ok"], result["validation"]
    assert original in draft and validate_s2(data,draft,assemble=False,date_cn="",model_raw=draft,request_id="repeat")["validation"]["ok"]
    rows.append({"case":case.name,"previous_r1_citations":previous.count(cite),"raw_citations":original.count(cite),
                 "assembled_citations":draft.count(cite),"validation":result["validation"],"original_body_preserved":original in draft,
                 "input_sha256":hashlib.sha256((case/"input.json").read_bytes()).hexdigest()})
print(json.dumps({"source":"archived training bodies only; deterministic replay, no DSH generation",
                  "cases":rows},indent=2,ensure_ascii=False))
