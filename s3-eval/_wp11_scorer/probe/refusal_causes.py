# -*- coding: utf-8 -*-
"""P1 ③ 共用工具：材料外数字的来源分类（**只读**，不改评分器）。

分类判据沿用 `_wp10_refusal/analyze_refusal.py`（GPU-RESULTS.md §3 的四分法），
只补一处：中文数量 span（如「五年」）抽不出阿拉伯数字时，`digits == ""` 必须直接
判 invented，否则空串会误中语料索引里的连续空格。修正后四类合计 83 处、与归档
`gpu-refusal-analysis.json` 的 26/29/21/7 完全一致。

  hotline     渠道号：1 开头 5–6 位 / 0 开头 3–4 位区号 / 9 开头 5–6 位
  query_echo  数字出现在用户问句里（字符串子串）
  corpus_num  数字在语料 chunks 里确实存在（可溯源，但不在 material∪context）
  invented    语料里查不到 = 模型自造
"""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parents[1]

HOTLINE = re.compile(r"^(?:1\d{4,5}|0\d{2,3}|9\d{4,5})$")
YEAR = re.compile(r"^(?:19|20)\d{2}$")

REF_SET = S3 / "_wp10_refusal" / "run-set" / "eval-37-refusal.jsonl"
REF_RUNS = S3 / "_wp10_refusal" / "runs" / "s1-rag-lightrag"
CHUNKS = S3 / "_cache" / "s1kb" / "chunks.jsonl"

_CORPUS_INDEX = None


def load(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def load_items() -> dict[str, dict]:
    return {it["id"]: it for it in load(REF_SET)}


def split_span(span: str) -> tuple[str, str]:
    """'22个工作日' → ('22','个工作日')；'五年' → ('','五年')。"""
    s = (span or "").strip()
    m = re.match(r"^(\d+(?:\.\d+)?)(.*)$", s)
    return (m.group(1), m.group(2)) if m else (re.sub(r"\D", "", s), s)


def corpus_digit_index() -> str:
    """语料全部数字串拼串（数字间加空格，避免跨数字误配）。"""
    global _CORPUS_INDEX
    if _CORPUS_INDEX is None:
        parts = [" ".join(re.findall(r"\d+", c.get("text") or "")) for c in load(CHUNKS)]
        _CORPUS_INDEX = " " + " ".join(parts) + " "
    return _CORPUS_INDEX


def in_corpus(digits: str) -> bool:
    if not digits:
        return False
    return f" {digits} " in corpus_digit_index()


def classify(span: str, query: str) -> str:
    digits, _tail = split_span(span)
    if HOTLINE.match(digits or ""):
        return "hotline"
    if digits and digits in (query or ""):
        return "query_echo"
    if YEAR.match(digits or "") and digits in (query or ""):
        return "query_echo"
    if in_corpus(digits):
        return "corpus_num"
    return "invented"


def retrieval_text_of_hits(hits: list) -> str:
    """与 runner 的 `retrieval_text_of` 同构：title + snippet 用换行拼接。"""
    parts = []
    for h in hits:
        parts.append(str(h.get("title") or ""))
        parts.append(str(h.get("snippet") or ""))
    return "\n".join(parts)


def retrieval_text_of_run(run_id: str) -> str:
    p = REF_RUNS / run_id / "trajectory.json"
    if not p.exists():
        return ""
    traj = json.loads(p.read_text(encoding="utf-8"))
    parts = []
    for st in traj.get("retrievals") or []:
        hits = st.get("results") or []
        if not hits:
            continue
        parts.append(retrieval_text_of_hits(hits))
    return "\n".join(parts)
