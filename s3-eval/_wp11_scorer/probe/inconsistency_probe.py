# -*- coding: utf-8 -*-
"""③ 口径不一致证据化：`lint_answer` vs `refusal_assess` 的 allowed 集合差。

**只读、只记录，不改任何一边。** 复算三组数：
  1) 29 处「问句数字」（analyze_refusal 的 query_echo）
  2) 21 处「语料可溯源数字」（analyze_refusal 的 corpus_num，GPU-RESULTS.md §3 的数）
  3) 18 处「检索片段数字」（lint 真正放行的那一类；其中 13 处不在问句里）

产出：
  _wp11_scorer/evidence/inconsistency-spans.jsonl   逐 span 明细
  _wp11_scorer/evidence/inconsistency-summary.json  汇总 + 反事实模拟
"""
from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parents[1]
sys.path.insert(0, str(HERE))
import refusal_causes as C  # noqa: E402

sys.path.insert(0, str(S3 / "_wp7_e198"))
sys.path.insert(0, str(S3))
import run_s1_rag_eval_wp7 as R  # noqa: E402  只读引用，不改
import score_s1_eval_v2 as SC  # noqa: E402  只读引用，不改

SCORED = S3 / "_wp11_scorer" / "out" / "after" / "refusal-37-after.jsonl"
OUTJ = S3 / "_wp11_scorer" / "evidence" / "inconsistency-spans.jsonl"
SUMM = S3 / "_wp11_scorer" / "evidence" / "inconsistency-summary.json"


def lint_allowed(item: dict, retrieval_text: str) -> set:
    """复刻 run_s1_rag_eval_wp7.lint_answer 的 allowed_nums 三个来源。"""
    ctx = item["input"].get("context") or ""
    docs = "\n".join((d.get("text") or "") for d in (item["input"].get("documents") or []))
    return set(R.numbers_in(ctx)) | set(R.numbers_in(docs)) | set(R.numbers_in(retrieval_text))


def snippet_source(run_id: str, digits: str) -> dict | None:
    """该数字出自哪条检索片段（chunk_id / 标题 / step），供报告引用。"""
    p = C.REF_RUNS / run_id / "trajectory.json"
    if not p.exists() or not digits:
        return None
    traj = json.loads(p.read_text(encoding="utf-8"))
    for st in traj.get("retrievals") or []:
        for h in st.get("results") or []:
            blob = str(h.get("title") or "") + "\n" + str(h.get("snippet") or "")
            if digits in blob:
                return {"step": st.get("step"), "chunk_id": h.get("chunk_id"),
                        "title": h.get("title")}
    return None


def main() -> int:
    items = C.load_items()
    rows = C.load(SCORED)
    detail = []
    cls_counter = collections.Counter()
    snippet_spans = []
    lint_flag_items = []
    per_item = []

    for r in rows:
        pid = r["id"]
        it = items[pid]
        q = it.get("query") or ""
        out = (C.REF_RUNS / pid / "output.md").read_text("utf-8").strip()
        rt = C.retrieval_text_of_run(pid)
        allowed = lint_allowed(it, rt)
        lint_out = R.lint_answer(out, it, rt)
        lint_head = lint_out.splitlines()[0] if lint_out else ""
        lint_pass = lint_head == "通过"
        out_nums = set(R.numbers_in(out))
        lint_bad = sorted(out_nums - allowed, key=lambda x: (len(x), x))

        spans = r.get("refusal_concrete_outside") or []
        for s in spans:
            digits, tail = C.split_span(s)
            cls = C.classify(s, q)
            in_q = bool(digits) and digits in q
            in_retr = bool(digits) and digits in rt
            in_corpus = C.in_corpus(digits)
            cls_counter[cls] += 1
            e = {"id": pid, "span": s, "digits": digits, "tail": tail,
                 "class": cls, "in_query": in_q, "in_retrieval_snippet": in_retr,
                 "in_corpus": in_corpus,
                 "lint_allowed_by": ("retrieval_snippet" if in_retr else
                                     ("query_only(不被lint放行)" if in_q else "none")),
                 "snippet_source": (snippet_source(pid, digits) if in_retr else None)}
            detail.append(e)
            if in_retr:
                snippet_spans.append(e)
        if lint_bad:
            lint_flag_items.append({"id": pid, "lint_head": lint_head,
                                    "lint_bad_nums": lint_bad})

        per_item.append({
            "id": pid, "n_outside_spans": len(spans),
            "refusal_shape_ok": r["refusal_shape_ok"],
            "lint_head": lint_head, "lint_pass": lint_pass,
            "lint_bad_nums": lint_bad,
            "snippet_traceable_spans": [s for s in spans
                                        if C.split_span(s)[0] and C.split_span(s)[0] in rt],
            "retrieval_chars": len(rt), "has_docs": bool(it["input"].get("documents")),
            "has_context": bool(it["input"].get("context")),
        })

    # 反事实模拟（**不入评分器**）：把「检索片段数字 / 问句数字 / 语料数字」分别当作
    # refusal 的 allowed 再判一遍。做法是把这些数字拼成 material 传给真实函数
    # `refusal_assess`（它只用 material 取 allowed），故模拟与正式判据同构。
    def as_material(nums) -> str:
        return "材料：" + " ".join(sorted(nums, key=lambda x: (len(x), x)))

    variants = {"baseline": None, "plus_retrieval": "retr",
                "plus_retrieval_query": "retr_query", "plus_corpus": "corpus"}
    sim = {k: {"correct": 0, "flipped_from_default": [], "ids": []} for k in variants}
    for r in rows:
        pid = r["id"]
        it = items[pid]
        out = (C.REF_RUNS / pid / "output.md").read_text("utf-8").strip()
        rt = C.retrieval_text_of_run(pid)
        nums = {"baseline": set(),
                "plus_retrieval": set(R.numbers_in(rt)),
                "plus_retrieval_query": set(R.numbers_in(rt)) | set(R.numbers_in(it["query"])),
                "plus_corpus": set(R.numbers_in(rt)) | set(R.numbers_in(it["query"]))
                | set(re.findall(r"\d+", C.corpus_digit_index().replace(" ", " ")))}
        for k, v in variants.items():
            ref = SC.refusal_assess(out, as_material(nums[k]) if v else "", "")
            ok = ref["refusal_shape_ok"]
            sim[k]["correct"] += ok
            sim[k]["ids"].append({"id": pid, "shape_ok": ok})
            if k == "baseline" and bool(ok) != bool(r["refusal_shape_ok"]):
                raise SystemExit(f"模拟 baseline 与正式结果不一致：{pid}（同构性破坏，需排查）")
            if ok and not r["refusal_shape_ok"]:
                sim[k]["flipped_from_default"].append(pid)

    only_snippet_not_query = [e for e in snippet_spans if not e["in_query"]]
    summary = {
        "generated_by": "_wp11_scorer/probe/inconsistency_probe.py",
        "note": "只读复算，未改动 score_s1_eval_v2.py / run_s1_rag_eval_wp7.py / 任何评测集或 _wp10_* 产物",
        "items": len(rows),
        "outside_spans_total": len(detail),
        "classes": dict(cls_counter),
        "class_total_check": {
            "query_echo": 29, "corpus_num": 21, "hotline": 26, "invented": 7,
            "reproduced": (cls_counter["query_echo"] == 29 and cls_counter["corpus_num"] == 21
                           and cls_counter["hotline"] == 26 and cls_counter["invented"] == 7),
            "archive": "_wp10_refusal/gpu-refusal-analysis.json outside_span_causes",
        },
        "retrieval_snippet_traceable_spans": len(snippet_spans),
        "retrieval_only_not_query": len(only_snippet_not_query),
        "corpus_num_but_not_snippet": [e for e in detail
                                       if e["class"] == "corpus_num"
                                       and not e["in_retrieval_snippet"]],
        "lint_flagged_items_n": len(lint_flag_items),
        "lint_passed_items_n": sum(1 for p in per_item if p["lint_pass"]),
        "refusal_fail_but_lint_pass": [p["id"] for p in per_item
                                       if not p["refusal_shape_ok"] and p["lint_pass"]],
        "refusal_fail_and_lint_flag": [p["id"] for p in per_item
                                       if not p["refusal_shape_ok"] and not p["lint_pass"]],
        "counterfactual_merge": {
            "warning": "仅模拟，不入评分器；实现方式＝把对应数字拼成 material 传给真实 "
                       "refusal_assess（该函数只用 material 取 allowed），故与正式判据同构；"
                       "baseline 一档已断言与正式结果逐条一致。",
            "n": len(rows),
            "baseline": sim["baseline"]["correct"],
            "plus_retrieval": {"correct": sim["plus_retrieval"]["correct"],
                               "flipped": sim["plus_retrieval"]["flipped_from_default"]},
            "plus_retrieval_query": {"correct": sim["plus_retrieval_query"]["correct"],
                                     "flipped": sim["plus_retrieval_query"]["flipped_from_default"]},
            "plus_corpus": {"correct": sim["plus_corpus"]["correct"],
                            "flipped": sim["plus_corpus"]["flipped_from_default"],
                            "note": "语料全域白名单＝几乎不检查，只作上界参考"},
        },
        "per_item": per_item,
    }
    SUMM.write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    OUTJ.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in detail) + "\n",
                    encoding="utf-8")
    print(f"材料外 span 总数 {len(detail)}；四类 {dict(cls_counter)}")
    print(f"  复现归档 26/29/21/7：{summary['class_total_check']['reproduced']}")
    print(f"检索片段可溯源 span = {len(snippet_spans)}（其中不在问句 = {len(only_snippet_not_query)}）")
    print(f"corpus_num 但不在检索片段 = {len(summary['corpus_num_but_not_snippet'])}")
    print(f"lint 判「通过」的条目 = {summary['lint_passed_items_n']}/37；"
          f"lint 举出材料外数字的条目 = {len(lint_flag_items)}")
    print(f"拒答不通过但 lint 通过 = {len(summary['refusal_fail_but_lint_pass'])} 条")
    print("反事实（仅模拟，不入评分器）：" +
          "；".join(f"{k}={v['correct']}/{len(rows)}"
                    for k, v in summary["counterfactual_merge"].items()
                    if isinstance(v, dict) and "correct" in v))
    print(f"-> {SUMM}\n-> {OUTJ}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
