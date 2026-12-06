"""Adapt only public task inputs; ground truth and output documents never enter POST bodies."""
import hashlib
import json
import re
from pathlib import Path

out = Path(__file__).resolve().parent
dataset = out.parents[1] / "s3-eval/s2-eval-set-v1.2.jsonl"
holdout = {4, 9, 12, 34, 40, 43, 46}
rows = []
for line in dataset.read_text(encoding="utf-8-sig").splitlines():
    src = json.loads(line)
    kind = src["sub_scenario"]
    if kind not in {"通知","请示","报告"}:
        continue
    number = int(src["id"].split("-")[-1])
    task = src["input"]["context"]
    agency = re.search(r"发文机关：([^\n]+)", task)[1]
    receiver = re.search(r"主送(?:范围|机关)：([^\n]+)", task)[1]
    subject = re.search(r"《(.+)》", src["query"])
    if not subject or src["provenance"]["title"] not in src["query"]:
        raise ValueError(src["id"] + " title missing in public instruction")
    title = src["provenance"]["title"]
    subject = title.removeprefix(agency).removeprefix("关于").removesuffix(kind).removesuffix("的")
    docs = src["input"]["documents"]
    refs = [{**{k:d[k] for k in ("doc_id","title")}, "text": d["text"][:8000]} for d in docs]
    elements = {"issuing_agency":agency,"main_recipient":receiver,"subject":subject,"task_brief": task}
    if "全文见参考材料" in task and re.search(r"^- 依据：.+全文见参考材料 ref-1",task,re.M):
        elements["basis"] = [docs[0]["title"]]
    row = {"case_id":src["id"],"split":"holdout" if number in holdout else "main",
           "material_stratum":"with_files" if docs else "no_files",
           "source_type":"历史公开公文回顾构题，来源地址沿用本地快照",
           "source_url":src["provenance"]["url"],"original_lengths":[len(d["text"]) for d in docs],
           "input":{"doc_type":kind,"elements":elements,"references":refs}}
    rows.append(row)
def write(name, items):
    (out/name).write_text("".join(json.dumps(r,ensure_ascii=False)+"\n" for r in items),encoding="utf-8")
assert len(rows)==28 and sum(bool(r["input"]["references"]) for r in rows)==18
write("cases.jsonl",rows)
write("main.jsonl",[r for r in rows if r["split"]=="main"])
write("holdout.jsonl",[r for r in rows if r["split"]=="holdout"])
print("dataset SHA256",hashlib.sha256(dataset.read_bytes()).hexdigest())
