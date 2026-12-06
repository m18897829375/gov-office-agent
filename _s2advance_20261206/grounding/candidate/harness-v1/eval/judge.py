#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Judge 适配器（M4 校准管线的一半：**只提供接口与取数，不伪造 κ**）。

两个后端
--------
- `OfflineStubJudge`：确定性规则，只在单测与离线冒烟用；输出 `synthetic=True`。
- `HttpJudge`：OpenAI 兼容端点（默认**不启用**，需显式传 `--judge-url`）。

校准（Cohen's κ）放在 `calibrate.py`；本模块只负责"一条样本 → 一个分数"，
以及标签文件读取，避免把"判定"与"统计"混在一起。
"""

from __future__ import annotations

import csv
import hashlib
import json
import re
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Protocol

LABEL_COLUMNS = ("case_id", "rubric", "judge1", "judge2", "human")
SCORE_MIN, SCORE_MAX = 0.0, 1.0


@dataclass(frozen=True)
class JudgeResult:
    score: float
    rationale: str = ""
    synthetic: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "score": self.score,
            "rationale": self.rationale,
            "synthetic": self.synthetic,
            "meta": self.meta,
        }


class Judge(Protocol):
    name: str

    def score(self, item: Mapping[str, Any], output: str, rubric: str) -> JudgeResult: ...


def _clamp(value: float) -> float:
    return max(SCORE_MIN, min(SCORE_MAX, float(value)))


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[\s，。；、,.;]+", text) if t]


class OfflineStubJudge:
    """确定性桩：**不是真实 judge**，输出 `synthetic=True`。

    规则（可解释、无随机）：
    - rubric 以 `nonempty` 开头 → 输出非空即 1.0；
    - rubric 以 `contains:` 开头 → 冒号后关键词全部出现即 1.0，否则 0.0；
    - 其余 → 与 `item["gold_answer"]` 的字符 bigram 覆盖率（0–1）。
    """

    name = "offline-stub"

    def score(self, item: Mapping[str, Any], output: str, rubric: str) -> JudgeResult:
        text = (output or "").strip()
        rubric = (rubric or "").strip()
        if rubric.startswith("nonempty"):
            return JudgeResult(1.0 if text else 0.0, "nonempty", synthetic=True)
        if rubric.startswith("contains:"):
            keys = [k.strip() for k in rubric.split(":", 1)[1].split("|") if k.strip()]
            hit = [k for k in keys if k in text]
            score = 1.0 if keys and len(hit) == len(keys) else 0.0
            return JudgeResult(score, f"contains {len(hit)}/{len(keys)}", synthetic=True)
        gold = str(item.get("gold_answer") or "")
        if not gold:
            return JudgeResult(1.0 if text else 0.0, "no-gold", synthetic=True)
        grams = {gold[i : i + 2] for i in range(max(0, len(gold) - 1))}
        got = {text[i : i + 2] for i in range(max(0, len(text) - 1))}
        recall = len(grams & got) / len(grams) if grams else 0.0
        return JudgeResult(_clamp(recall), f"bigram recall {recall:.3f}", synthetic=True)


class HttpJudge:
    """OpenAI 兼容端点；默认不启用。失败即抛错（由调用方决定 fail-closed）。"""

    name = "http"

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        api_key: str = "EMPTY",
        timeout: int = 60,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout

    def _prompt(self, item: Mapping[str, Any], output: str, rubric: str) -> str:
        question = item.get("question") or item.get("original") or item.get("text") or ""
        return (
            "你是政务公文评测的评分员。按 rubric 给候选输出打分，输出 **0 到 1 的小数**，"
            "只输出数字，不要解释。\n\n"
            f"rubric: {rubric}\n\n题目：\n{question}\n\n候选输出：\n{output}\n"
        )

    def score(self, item: Mapping[str, Any], output: str, rubric: str) -> JudgeResult:
        payload = {
            "model": self.model,
            "temperature": 0,
            "max_tokens": 16,
            "messages": [{"role": "user", "content": self._prompt(item, output, rubric)}],
        }
        req = urllib.request.Request(
            self.base_url + "/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
        match = re.search(r"-?\d+(?:\.\d+)?", str(text))
        if not match:
            raise ValueError(f"judge output has no number: {text!r}")
        return JudgeResult(_clamp(float(match.group(0))), str(text).strip()[:200], synthetic=False)


def load_labels(path: str | Path) -> list[dict[str, Any]]:
    """读标签 CSV；空值保持为空字符串（**不把缺失当 0**）。"""
    rows: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in LABEL_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"labels csv missing columns: {missing}")
        for row in reader:
            rows.append({k: (row.get(k) or "").strip() for k in LABEL_COLUMNS})
    return rows


def _num(value: Any) -> float | None:
    text = str(value).strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def cohen_kappa(left: Iterable[Any], right: Iterable[Any]) -> float | None:
    """Cohen's κ（两评分者、类别型）。任一侧为空 → None；pe==1 时按 po 取值定义。"""
    a = list(left)
    b = list(right)
    if not a or len(a) != len(b):
        return None
    n = len(a)
    labels = sorted({str(x) for x in a} | {str(x) for x in b})
    po = sum(1 for x, y in zip(a, b) if str(x) == str(y)) / n
    pe = 0.0
    for label in labels:
        pe += (sum(1 for x in a if str(x) == label) / n) * (sum(1 for y in b if str(y) == label) / n)
    if pe >= 1.0:
        return 1.0 if po >= 1.0 else 0.0
    return (po - pe) / (1.0 - pe)


def fingerprint_rows(rows: Iterable[Mapping[str, Any]]) -> str:
    """标签集指纹：用于报告里绑定"这次校准用的是哪份标签"。"""
    canonical = json.dumps(list(rows), ensure_ascii=False, sort_keys=True)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()
