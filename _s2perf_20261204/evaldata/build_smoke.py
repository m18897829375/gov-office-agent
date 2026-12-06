import json
from pathlib import Path
base = Path(__file__).resolve().parent
sample = json.loads((base.parents[1]/"harness-v1/scenarios/e2e/fixtures/s2_demo.json").read_text(encoding="utf-8"))
row = {"case_id": "smoke-fixture-01", "input": sample["input"], "source_type": "合成；仅冒烟。来源 harness-v1/scenarios/e2e/fixtures/s2_demo.json 的 input 字段"}
(base/"smoke.jsonl").write_text(json.dumps(row,ensure_ascii=False)+"\n",encoding="utf-8")
