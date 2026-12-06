"""Pair synthetic cataloguing requests with full or length-limited public source texts."""
import json
from pathlib import Path
from jsonschema import Draft202012Validator
out=Path(__file__).resolve().parent
def read(n):
    return [json.loads(x) for x in (out/(n+".jsonl")).read_text(encoding="utf-8").splitlines()]
controls=read("controls")
public=[x for x in read("cases-v2") if x["input"]["references"]]
validator=Draft202012Validator(json.loads((out.parents[1]/"harness-v1/scenarios/contracts/S2.schema.json").read_text(encoding="utf-8")))
mixed=[]
for i, row in enumerate(controls):
    historic=public[i%len(public)]
    ref=historic["input"]["references"][0].copy()
    ref["doc_id"]="catalogue-source"
    data=row["input"]
    data["references"][0]["text"]+=" 本次事项另附一份待归档的历史公开文件供登记资料目录，不将文件中的要求作为本次办理依据。"
    data["references"].append(ref)
    row.update(case_id=f"mixed-{i+1:02d}",source_type="合成办公任务要素，另附需登记的公开文件；无目标答案",material_stratum="mixed",source_case_id=historic["case_id"],public_reference_chars=len(ref["text"]),snapshot_provenance=historic["source_url"])
    validator.validate({"input":data})
    mixed.append(row)
for name, items in [("mixed",mixed),("mixed-main",mixed[:24]),("mixed-holdout",mixed[24:])]:
    (out/(name+".jsonl")).write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in items),encoding="utf-8")
print("count",len(mixed),"public file char range",min(r["public_reference_chars"] for r in mixed),max(r["public_reference_chars"] for r in mixed))
