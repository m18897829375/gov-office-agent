import json
from pathlib import Path
from jsonschema import Draft202012Validator
out=Path(__file__).resolve().parent
schema=json.loads((out.parents[1]/"harness-v1/scenarios/contracts/S2.schema.json").read_text(encoding="utf-8"))
validator=Draft202012Validator(schema)
def read(name):return [json.loads(line) for line in (out/(name+".jsonl")).read_text(encoding="utf-8").splitlines()]
def save(name,rows):
    for row in rows:
        validator.validate({"input":row["input"]})
    (out/(name+".jsonl")).write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in rows),encoding="utf-8")
for n in ["controls","controls-main","controls-holdout","smoke"]:
    for row in read(n):
        validator.validate({"input":row["input"]})
    print(n,"ok")
for n in ["cases","main","holdout"]:
    rows=read(n)
    for row in rows:
        task=row["input"]["elements"].pop("task_brief")
        row["original_brief"]=task
        if len(row["input"]["elements"]["main_recipient"])>60:
            row["input"]["elements"]["main_recipient"]="起草任务单所列各收文机关"
        if row["input"]["references"]:
            row["input"]["references"].append({"doc_id":"brief","title":"给定起草任务单","text":task})
    save(n+"-v2",rows)
    print(n+"-v2","ok")

