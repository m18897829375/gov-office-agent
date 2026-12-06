"""从原始任务响应、会话元数据和公开集重新计数；不发起网络请求。"""
import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "harness-v1"))
from scenarios.validators import check_citations


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


cases = {}
for name, directory in [
    ("answer", "product"), ("refuse", "product"), ("minutes", "product"),
    ("refuse-verified", "product-after"), ("public-minutes-verified", "product-after"),
    ("public-answer-verified", "public-policy"), ("public-answer-claims", "claim-fix"),
    ("public-answer-indexed", "indexed"), ("public-assigned-indexed", "indexed"),
    ("public-answer-final-contract", "final-contract"), ("refuse-final-contract", "final-contract"),
    ("public-assigned-final-contract", "deadline-final"),
]:
    r = load(HERE / f"{name}.json")
    snapshot = r
    if not r.get("view"):
        snapshot = load(HERE / f"{name}-after-error.json")
    view, response = snapshot["view"], r["response"]
    output = view["head"]["output"]
    session = snapshot["sessions"]["session"]["session_id"]
    meta = next(p for p in (HERE / directory / "dsh").glob("*/meta.json") if load(p)["session_id"] == session)
    assert view["generator"]["mock"] is False and view["generator"]["kind"] == "dsh"
    case = dict(state=view["state"], revision=view["current_revision"], elapsed_s=r["elapsed_s"],
                session=session, meta=str(meta.relative_to(HERE)), mock=view["generator"]["mock"],
                http=r["status"], generation_status=view["generation_status"])
    if r["scenario"] == "S1":
        citations = output["citations"]
        check = check_citations(r["input"]["documents"], citations)
        case.update(refused=output["refused"], citations=len(citations),
                    in_clause=sum(c["article_found"] and c["quote_found"] for c in check["per_citation"]),
                    valid=output["validation"]["ok"])
        events = [json.loads(line) for line in (meta.parent / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        selections = []
        for event in events:
            args = event.get("input") or event.get("args")
            structured = args.get("output") if isinstance(args, dict) else None
            if event.get("type") == "tool_call" and isinstance(structured, dict) and "evidence_ids" in structured:
                selections.append({"tool": event.get("tool") or event.get("name"),
                                   "source_version": structured.get("source_version"), "ids": structured["evidence_ids"]})
        case["source_selections"] = selections
    else:
        case.update(decisions=output["decisions"], actions=output["action_items"],
                    attendees_match=output["attendees"] == [a["name"] for a in r["input"]["attendees"]])
    cases[name] = case

rows = [json.loads(line) for line in (ROOT / "s3-eval/s3-contract-eval-v1.jsonl").read_text(encoding="utf-8").splitlines()]
actions = [a for r in rows for a in r["expected"]["action_items"]]
inventory = dict(records=len(rows), subsets=Counter(r["sub_set"] for r in rows),
                 actions=len(actions), owners=sum(bool(a["owner"]) for a in actions),
                 deadlines=Counter(a["deadline"] for a in actions))
print(json.dumps(dict(cases=cases, public_gold_inventory=inventory), ensure_ascii=False, indent=2))
