#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公共工具：知识库索引、文本归一化、引用解析、统计。"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
KB_FILE = ROOT / "kb" / "corpus.json"
RUNS_DIR = ROOT / "runs"

SCENARIOS = ["policy_qa", "proofread", "extraction"]

# ---------------------------------------------------------------- 数据加载


def load_jsonl(path: Path) -> list[dict]:
    items = []
    with path.open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError as exc:  # pragma: no cover
                raise ValueError(f"{path.name}:{lineno} JSON 解析失败: {exc}") from exc
    return items


def load_scenario(name: str) -> list[dict]:
    return load_jsonl(DATA_DIR / f"{name}.jsonl")


class KB:
    """知识库索引：文号、标题、条款数、条款正文。"""

    def __init__(self, corpus: dict):
        self.corpus = corpus
        self.version = corpus["kb_version"]
        self.docs: dict[str, dict] = {}
        self.by_number: dict[str, str] = {}
        for doc in corpus["docs"]:
            self.docs[doc["doc_id"]] = doc
            self.by_number[norm(doc["number"])] = doc["doc_id"]

    def n_articles(self, doc_id: str) -> int:
        return len(self.docs[doc_id]["articles"])

    def article_text(self, doc_id: str, no: int) -> str:
        for art in self.docs[doc_id]["articles"]:
            if art["no"] == no:
                return art["text"]
        return ""

    def all_text(self) -> str:
        out = []
        for doc in self.docs.values():
            out.append(f"《{doc['title']}》（{doc['number']}，{doc['issuer']}，{doc['date']}）")
            for art in doc["articles"]:
                out.append(f"第{cn_num(art['no'])}条 {art['text']}")
            out.append("")
        return "\n".join(out)

    def units(self) -> set[str]:
        """从知识库发布机关里抽机构名，用于抽取场景的幻觉检测。"""
        units: set[str] = set()
        for doc in self.docs.values():
            for part in re.split(r"[、，]", doc["issuer"]):
                part = part.strip()
                if part:
                    units.add(part)
                    units.add(part.replace("中共", "").replace("云山县", ""))
        return units


def load_kb() -> KB:
    return KB(json.loads(KB_FILE.read_text(encoding="utf-8")))


# ---------------------------------------------------------------- 文本归一化

_PUNCT = str.maketrans(
    {
        "，": ",",
        "。": ".",
        "、": ",",
        "；": ";",
        "：": ":",
        "（": "(",
        "）": ")",
        "【": "[",
        "】": "]",
        "〔": "[",
        "〕": "]",
        "《": "<",
        "》": ">",
        "“": '"',
        "”": '"',
        "‘": "'",
        "’": "'",
        "　": " ",
        "－": "-",
        "—": "-",
        "–": "-",
    }
)

_CJK_NUM = {"零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
            "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}


def norm(text: str) -> str:
    """归一化：全角标点转半角、去空白、转小写。用于宽松匹配。"""
    return re.sub(r"\s+", "", (text or "").translate(_PUNCT)).lower()


def cn_num(n: int) -> str:
    if n < 10:
        return "零一二三四五六七八九"[n]
    if n < 20:
        return "十" + ("零一二三四五六七八九"[n % 10] if n % 10 else "")
    if n < 100:
        return "零一二三四五六七八九"[n // 10] + "十" + (
            "零一二三四五六七八九"[n % 10] if n % 10 else ""
        )
    return str(n)


def cn_to_int(token: str) -> int | None:
    token = token.strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if "十" in token:
        left, _, right = token.partition("十")
        tens = _CJK_NUM.get(left, 1) if left else 1
        ones = _CJK_NUM.get(right, 0) if right else 0
        return tens * 10 + ones
    return _CJK_NUM.get(token)


# ---------------------------------------------------------------- 引用解析

DOC_NO_RE = re.compile(r"([\u4e00-\u9fa5]{2,10})\s*[\[\(（〔]\s*(\d{4})\s*[\]\)）〕]\s*(\d+)\s*号")
ARTICLE_RE = re.compile(r"第\s*([0-9零一二三四五六七八九十]{1,4})\s*条")

_CLAIM_RE = re.compile(r"(根据|按照|依据|遵照|参照)[^。；;]{0,25}$")


def split_doc_no(match: re.Match) -> str:
    prefix, year, seq = match.group(1), match.group(2), match.group(3)
    return f"{prefix}〔{year}〕{seq}号"


def find_doc_mentions(text: str, kb: KB) -> list[tuple[int, str]]:
    """返回 [(位置, doc_id)]，按出现顺序。"""
    plain = text or ""
    hits: list[tuple[int, str]] = []
    for doc_id, doc in kb.docs.items():
        for probe in (doc["number"], doc["title"], doc_id):
            idx = plain.find(probe)
            if idx >= 0:
                hits.append((idx, doc_id))
                break
    return sorted(hits)


def check_citations(answer: str, expected: list[str], kb: KB) -> dict:
    """校验引用：必须引到的条款是否引到；是否引用了不存在的条款。

    expected 形如 ["YS-CK-2025-007#3", "YS-CK-2025-007"]。
    """
    plain = answer or ""
    n = norm(plain)
    mentions = find_doc_mentions(plain, kb)
    violations: list[str] = []
    satisfied = True
    details = []

    # 1) 必须引用
    for spec in expected:
        doc_id, _, art = spec.partition("#")
        doc = kb.docs.get(doc_id)
        if doc is None:
            details.append({"spec": spec, "ok": False, "why": "题目引用了不存在的 doc_id"})
            satisfied = False
            continue
        doc_hit = norm(doc["number"]) in n or norm(doc["title"]) in n or doc_id in n
        art_hit = True
        if art:
            want = int(art)
            art_hit = any(cn_to_int(m.group(1)) == want for m in ARTICLE_RE.finditer(plain))
            if not art_hit:
                # 允许“第九十九”这类中文写法已被 ARTICLE_RE 覆盖；再兜底看归一化文本
                art_hit = f"第{want}条" in n
        ok = doc_hit and art_hit
        satisfied = satisfied and ok
        details.append({"spec": spec, "ok": ok, "doc_hit": doc_hit, "art_hit": art_hit})

    # 2) 不存在的条款（幻觉）。注意：为了否认而提到“第99条”的，不算幻觉。
    _DENY = ("不存在", "没有", "无此", "未规定", "查无", "并无", "未设")
    for match in ARTICLE_RE.finditer(plain):
        no = cn_to_int(match.group(1))
        if not no:
            continue
        head = plain[max(0, match.start() - 12): match.start()]
        if any(word in head for word in _DENY):
            continue
        owner = None
        for pos, doc_id in mentions:
            if pos <= match.start():
                owner = doc_id
        if owner is None:
            for pos, doc_id in mentions:
                owner = doc_id  # 文中任意位置提到过
                break
        if owner is None:
            continue
        if no > kb.n_articles(owner):
            violations.append(f"引用不存在的条款：{kb.docs[owner]['number']} 只有 {kb.n_articles(owner)} 条，却引用第{no}条")

    # 3) 编造文号：出现“根据/按照……《云山X〔YYYY〕N号》”但库里没有
    known = set(kb.by_number)
    for match in DOC_NO_RE.finditer(plain):
        full = split_doc_no(match)
        if norm(full) in known:
            continue
        head = plain[max(0, match.start() - 30): match.start()]
        if _CLAIM_RE.search(head):
            violations.append(f"引用了知识库中不存在的文号：{full}")

    return {
        "satisfied": satisfied,
        "details": details,
        "violations": violations,
        "fabricated": bool(violations),
    }


# ---------------------------------------------------------------- 文本相似度


def bigrams(text: str) -> set[str]:
    s = norm(text)
    if len(s) < 2:
        return {s} if s else set()
    return {s[i: i + 2] for i in range(len(s) - 1)}


def jaccard(a: str, b: str) -> float:
    ga, gb = bigrams(a), bigrams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


_NEGATIONS = ("不", "未", "无", "禁止", "严禁", "避免", "勿", "非")


def contains_non_negated(haystack: str, needle: str, window: int = 4) -> bool:
    """在归一化文本中查找短语，跳过被否定的出现（避免“不可以直接指定”被判违规）。"""
    h = norm(haystack)
    nd = norm(needle)
    if not nd:
        return False
    start = 0
    while True:
        idx = h.find(nd, start)
        if idx < 0:
            return False
        prefix = h[max(0, idx - window): idx]
        if not any(neg in prefix for neg in _NEGATIONS):
            return True
        start = idx + 1


# ---------------------------------------------------------------- 统计


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def mean(values: Iterable[float]) -> float:
    values = list(values)
    return sum(values) / len(values) if values else 0.0


def pct(x: float) -> str:
    return f"{100 * x:.1f}%"
