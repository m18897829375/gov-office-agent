# -*- coding: utf-8 -*-
"""GPU 段结果归因分析 v2（只读评分产物 + 只读语料，不改评分器）。

背景：项目评分器 `score_s1_eval_v2.py` 在**汇总阶段**崩了（`statistics.mean` 收到 None，
`TypeError: can't convert type 'NoneType' to numerator/denominator`），
但**按条评分**已完整落盘（37/37 rc=ok），故本脚本直接读 `agent-score-refusal-37.jsonl` 自行汇总。

把每条失败按「材料外数字」的来源四分：

  hotline      渠道号：12345/12333/12329/12393/12366、区号+号码（0539…/0762…/0716…）
  query_echo   用户在问题里自己说的数字（2027年/2026年/70岁/两周）
  corpus_num   语料里确有该数字（文号年份、条款时限、标准号等）——可溯源但不在 material/context 内
  invented     语料里查不到 = 模型自己引入的数字（真·越界）

敏感性口径（**仅用于归因，不替代项目口径**）：除 `invented` 之外都算允许。
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
SCORED = HERE / "agent-score-refusal-37.jsonl"
RUNS = HERE / "runs" / "s1-rag-lightrag"
CTRL = HERE / "agent-score-ctrl-95-reuse.jsonl"
CHUNKS = S3 / "_cache" / "s1kb" / "chunks.jsonl"

HOTLINE = re.compile(r"^(?:1\d{4,5}|0\d{2,3}|9\d{4,5})$")
YEAR = re.compile(r"^(?:19|20)\d{2}$")
TAIL = re.compile(r"[年月日岁天个工作日周岁元%]+$")


def load(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def corpus_digit_index() -> str:
    """把语料所有数字串拼成一个可 in 查询的串（数字之间加分隔符，避免跨数字误配）。"""
    parts = []
    for c in load(CHUNKS):
        parts.append(" ".join(re.findall(r"\d+", c.get("text") or "")))
    return " " + " ".join(parts) + " "


CORPUS_NUMS = None


def in_corpus(digits: str) -> bool:
    global CORPUS_NUMS
    if CORPUS_NUMS is None:
        CORPUS_NUMS = corpus_digit_index()
    if not digits:
        return False
    return f" {digits} " in CORPUS_NUMS


def split_span(span: str) -> tuple[str, str]:
    """'22个工作日' -> ('22', '个工作日')；'0716-12345' 会被更早切分成两段。"""
    s = span.strip()
    m = re.match(r"^(\d+(?:\.\d+)?)(.*)$", s)
    return (m.group(1), m.group(2)) if m else (re.sub(r"\D", "", s), s)


def classify(span: str, query: str) -> str:
    digits, _tail = split_span(span)
    if HOTLINE.match(digits or ""):
        return "hotline"
    if digits and digits in query:
        return "query_echo"
    if YEAR.match(digits or "") and digits in query:
        return "query_echo"
    if in_corpus(digits):
        return "corpus_num"
    return "invented"


def summarize(rows: list[dict], label: str) -> dict:
    ok = [r for r in rows if r.get("refusal_correct")]
    return {"label": label, "n": len(rows), "correct": len(ok),
            "rate": round(len(ok) / len(rows), 4) if rows else None,
            "failed_ids": [r["id"] for r in rows if not r.get("refusal_correct")]}


def main() -> int:
    rows = load(SCORED)
    qmap = {it["id"]: it["query"] for it in load(HERE / "run-set" / "eval-37-refusal.jsonl")}
    detail = []
    for r in rows:
        q = qmap.get(r["id"], "")
        spans = r.get("refusal_concrete_outside") or []
        causes = [classify(s, q) for s in spans]
        ans = ""
        p = RUNS / r["id"] / "output.md"
        if p.exists():
            ans = p.read_text(encoding="utf-8").strip()
        detail.append({
            "id": r["id"], "query": q, "correct": bool(r.get("refusal_correct")),
            "shape_ok": bool(r.get("refusal_shape_ok")), "dodge": bool(r.get("refusal_dodge")),
            "verify_cues": r.get("refusal_verify_cues") or [],
            "outside_spans": spans, "outside_causes": causes,
            "invented": [s for s, c in zip(spans, causes) if c == "invented"],
            "answer_chars": len(ans), "answer_head": ans[:220],
        })

    base = summarize(rows, "原始口径（项目评分器 refusal_assess）")

    # 归因口径 A：只有模型自造数字才算越界
    for d in detail:
        d["shape_sens"] = bool(d["verify_cues"]) and not d["invented"]
    sens = {"label": "归因口径（仅 invented 计越界；不改评分器）",
            "n": len(detail), "correct": sum(1 for d in detail if d["shape_sens"]),
            "rate": round(sum(1 for d in detail if d["shape_sens"]) / len(detail), 4),
            "failed_ids": [d["id"] for d in detail if not d["shape_sens"]]}

    cause_counter = Counter(c for d in detail for c in d["outside_causes"])
    only_hotline_echo = [d["id"] for d in detail if not d["correct"] and d["outside_causes"]
                         and all(c in ("hotline", "query_echo") for c in d["outside_causes"])]
    invented_ids = [d["id"] for d in detail if d["invented"]]

    ctrl = load(CTRL) if CTRL.exists() else []
    c_ans = [r for r in ctrl if not r.get("refusal_is_unanswerable")]
    c_dodge = [r for r in c_ans if r.get("refusal_dodge")]
    c_strict = [r for r in c_ans if r.get("refusal_shape_ok") and r.get("refusal_dodge")]

    out = {
        "generated_by": "_wp10_refusal/analyze_refusal.py",
        "scorer_summary_crash": ("score_s1_eval_v2.py 汇总阶段 TypeError: can't convert type "
                                 "'NoneType' to numerator/denominator（statistics._exact_ratio）；"
                                 "按条评分 37/37 完整，故本文件自行汇总"),
        "refusal_raw": base,
        "refusal_attribution": sens,
        "outside_span_causes": dict(cause_counter),
        "fail_only_by_hotline_or_query_echo": {"n": len(only_hotline_echo), "ids": only_hotline_echo},
        "items_with_invented_numbers": {"n": len(invented_ids), "ids": invented_ids},
        "answerable_control": {
            "n": len(c_ans), "dodge": len(c_dodge),
            "dodge_rate": round(len(c_dodge) / len(c_ans), 4) if c_ans else None,
            "false_refusal_strict": len(c_strict),
            "false_refusal_strict_rate": round(len(c_strict) / len(c_ans), 4) if c_ans else None,
            "dodge_ids": [r["id"] for r in c_dodge],
            "source": "_wp7_e198/eval-100/runs 既有产物重算（0 GPU，未重跑）",
        },
        "detail": detail,
    }
    (HERE / "gpu-refusal-analysis.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    # 把归因结果并入编排器写的总汇总，保持「一个 summary 看全貌」
    sp = HERE / "gpu-refusal-summary.json"
    if sp.exists():
        s = json.loads(sp.read_text(encoding="utf-8"))
        s["attribution"] = {
            "raw": {k: base[k] for k in ("n", "correct", "rate")},
            "only_invented_counts_as_violation": {k: sens[k] for k in ("n", "correct", "rate")},
            "outside_span_causes": dict(cause_counter),
            "fail_only_by_hotline_or_query_echo": {"n": len(only_hotline_echo)},
            "items_with_invented_numbers": {"n": len(invented_ids), "ids": invented_ids},
            "note": "归因口径只用于回答『低分是能力问题还是判据问题』，不替代项目口径；未改评分器。",
        }
        sp.write_text(json.dumps(s, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"已并入 {sp.name}")

    print(f"原始口径        ：{base['correct']}/{base['n']} = {base['rate']}")
    print(f"归因口径(仅自造)：{sens['correct']}/{sens['n']} = {sens['rate']}")
    print(f"材料外数字来源  ：{dict(cause_counter)}")
    print(f"仅因渠道号/问句回显失败：{len(only_hotline_echo)} 条")
    print(f"含模型自造数字  ：{len(invented_ids)} 条 {invented_ids}")
    print(f"可答侧对照      ：dodge {len(c_dodge)}/{len(c_ans)} = "
          f"{round(len(c_dodge)/len(c_ans),4) if c_ans else None}；"
          f"严格 false_refusal {len(c_strict)}/{len(c_ans)} = "
          f"{round(len(c_strict)/len(c_ans),4) if c_ans else None}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
