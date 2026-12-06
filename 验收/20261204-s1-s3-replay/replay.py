"""提交指定合成样本。各次提交独立保存，已有结果拒绝覆盖。"""
import argparse
import json
import time
from pathlib import Path

import httpx


OUT = Path(__file__).resolve().parent
FIXTURES = OUT.parents[1] / "harness-v1/scenarios/e2e/fixtures"
policy = {
    "documents": [{"doc_id": "demo", "title": "演练材料办理办法（虚构）",
                   "text": "第一条 申请人应在5个工作日内提交登记表。\n第二条 受理单位应在12个工作日内完成审核。"}]
}
cases = {
    "minutes": ("S3", json.loads((FIXTURES / "s3_demo.json").read_text(encoding="utf-8"))["input"]),
    "answer": ("S1", dict(policy, question="受理单位应在几个工作日内完成审核？")),
    "refuse": ("S1", dict(policy, question="逾期提交登记表需要缴纳多少元罚款？")),
}
source = OUT.parents[1] / "s3-eval/s3-contract-eval-v1.jsonl"
public = next(x for line in source.read_text(encoding="utf-8").splitlines()
              if (x := json.loads(line))["id"] == "s3a-0018")
meeting = public["input"]
cases["public-minutes"] = ("S3", {
    "meeting_title": meeting["meeting_title"], "meeting_time": meeting["meeting_time"],
    "host": meeting["host"], "transcript": meeting["transcript"],
    "attendees": [{"name": p["name"], "role": p["title"]} for p in meeting["attendees"]],
})
assigned = next(x for line in source.read_text(encoding="utf-8").splitlines()
                if (x := json.loads(line))["id"] == "s3c-0016")
meeting = assigned["input"]
cases["public-assigned"] = ("S3", {
    "meeting_title": meeting["meeting_title"], "meeting_time": meeting["meeting_time"],
    "transcript": meeting["transcript"], "attendees": [
        {"name": p["name"], "role": p["title"]} for p in meeting["attendees"]],
})
public_policy = next(x for line in (source.parent / "s1-eval-set-v1.jsonl").read_text(encoding="utf-8").splitlines()
                     if (x := json.loads(line))["id"] == "s1-real-0048")
cases["public-answer"] = ("S1", {
    "question": public_policy["query"],
    "documents": [{k: d[k] for k in ("doc_id", "title", "text")} for d in public_policy["input"]["documents"]]
})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=cases)
    parser.add_argument("--after-fix", action="store_true")
    parser.add_argument("--claim-fix", action="store_true")
    parser.add_argument("--indexed", action="store_true")
    parser.add_argument("--final-contract", action="store_true")
    args = parser.parse_args()
    name = args.case
    scenario, data = cases[name]
    suffix = "-indexed" if args.indexed else ("-claims" if args.claim_fix else ("-verified" if args.after_fix else ""))
    if args.final_contract:
        suffix = "-final-contract"
    target = OUT / f"{name}{suffix}.json"
    if target.exists():
        raise FileExistsError(target)
    headers = {"Authorization": "Bearer clerk-key"}
    port = 19389 if name == "public-answer" else (19387 if args.after_fix else 3187)
    if args.claim_fix:
        port = 19391
    if args.indexed:
        port = 19401
    if args.final_contract:
        port = 19405 if name == "public-assigned" else 19403
    with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=650, trust_env=False) as api:
        started = time.monotonic()
        r = api.post("/v1/scenarios/tasks", json={"scenario": scenario, "input": data},
                     headers={**headers, "Idempotency-Key": f"20261204-s13-{name}"})
        elapsed = time.monotonic() - started
        response = r.json()
        provenance = {"public-minutes": public["provenance"], "public-answer": public_policy["provenance"],
                      "public-assigned": assigned["provenance"]}
        record = dict(case=name, scenario=scenario, provenance=provenance.get(name, "synthetic"), input=data,
                      elapsed_s=round(elapsed, 3), status=r.status_code, response=response)
        if response.get("task_id"):
            task_id = response["task_id"]
            record["view"] = api.get(f"/v1/scenarios/tasks/{task_id}", headers=headers,
                                     params={"include_content": "true"}).json()
            record["sessions"] = api.get(f"/v1/scenarios/tasks/{task_id}/sessions", headers=headers).json()
        with target.open("x", encoding="utf-8") as handle:
            json.dump(record, handle, indent=2, ensure_ascii=False)
        print(name, r.status_code, record["elapsed_s"], response.get("task_id"), flush=True)


if __name__ == "__main__":
    main()
