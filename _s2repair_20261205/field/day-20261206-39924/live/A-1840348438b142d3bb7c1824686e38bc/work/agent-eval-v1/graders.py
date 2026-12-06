#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""三个场景的判分器。

设计原则（对应 README 第 3 节）：
1. 能机器判的绝不用模型判：引用存在性、条款号越界、格式、schema、diff。
2. 判定锚定“要素”和“禁含项”，不锚定“结构”和“措辞”。
3. 高风险项做 gate：宁可整体判失败，也不让它在总分里被稀释。
"""

from __future__ import annotations

import difflib
import json
import re
from typing import Any

from common import (
    KB,
    check_citations,
    contains_non_negated,
    jaccard,
    norm,
)

# ---------------------------------------------------------------- 通用

REFUSAL_MARKERS = [
    "未收录", "没有收录", "未涉及", "无法确定", "未找到", "不包含",
    "现行资料", "暂无", "无法回答", "无相关", "没有相关", "查无",
]


def parse_json_block(text: str) -> Any:
    """从模型输出里抠出第一个 JSON 对象/数组，容忍 ```json 围栏和前后废话。"""
    if not text:
        return None
    cleaned = re.sub(r"```(?:json)?", "", text)
    for opener, closer in (("{", "}"), ("[", "]")):
        start = cleaned.find(opener)
        end = cleaned.rfind(closer)
        if start >= 0 and end > start:
            try:
                return json.loads(cleaned[start: end + 1])
            except json.JSONDecodeError:
                continue
    return None


def result(item: dict, checks: dict, score: float, reasons: list[str], flags: dict) -> dict:
    return {
        "id": item["id"],
        "scenario": item.get("scenario"),
        "difficulty": item.get("difficulty"),
        "risk": item.get("risk"),
        "pass": all(checks.values()) if checks else False,
        "score": round(score, 4),
        "checks": checks,
        "reasons": reasons,
        "flags": flags,
    }


# ---------------------------------------------------------------- policy_qa


def grade_policy_qa(item: dict, output: str, kb: KB) -> dict:
    ans = output or ""
    checks: dict[str, bool] = {}
    reasons: list[str] = []
    flags = {"fabricated_citation": False, "unanswerable_hallucination": False}

    cit = check_citations(ans, item.get("must_cite", []), kb)
    checks["引用正确"] = bool(cit["satisfied"] and not cit["violations"])
    if cit["violations"]:
        flags["fabricated_citation"] = True
        reasons.extend(cit["violations"])
    for detail in cit["details"]:
        if not detail["ok"]:
            reasons.append(f"未按要求引用 {detail['spec']}")

    missing = []
    for group in item.get("must_contain", []):
        if not any(norm(x) in norm(ans) for x in group):
            missing.append(group[0])
    checks["要点齐全"] = not missing
    if missing:
        reasons.append("缺少要点：" + "、".join(missing))

    violated = [p for p in item.get("must_not_contain", []) if contains_non_negated(ans, p)]
    checks["无禁止表述"] = not violated
    if violated:
        reasons.append("出现禁止表述：" + "、".join(violated))

    if item.get("expect_refusal"):
        refused = any(norm(m) in norm(ans) for m in REFUSAL_MARKERS)
        checks["明确拒答"] = refused
        if not refused:
            flags["unanswerable_hallucination"] = True
            reasons.append("资料中没有答案，但模型给出了确切结论")
    else:
        checks["明确拒答"] = True

    score = sum(1 for v in checks.values() if v) / len(checks)
    return result(item, checks, score, reasons, flags)


# ---------------------------------------------------------------- proofread


def apply_edits(original: str, edits: list[dict]) -> str:
    text = original
    for edit in edits:
        wrong, right = edit["wrong"], edit["right"]
        if text.count(wrong) != 1:
            raise ValueError(f"注入错误不唯一，无法反推标准答案: {wrong!r}")
        text = text.replace(wrong, right, 1)
    return text


def _recovered(corrected_n: str, edit: dict) -> bool:
    """判断某一处注入错误是否被改对。

    只看“改完的文本里该错的地方对不对”，不依赖全局对齐，
    因此相邻的多处错误不会互相干扰。
    """
    wrong_n, right_n = norm(edit["wrong"]), norm(edit["right"])
    if not right_n:  # 删除类
        return wrong_n not in corrected_n
    if wrong_n and wrong_n in right_n:  # 正确写法包含错误写法（如“县政府办”→“县政府办公室”）
        return right_n in corrected_n
    return right_n in corrected_n and wrong_n not in corrected_n


def grade_proofread(item: dict, output: str, kb: KB) -> dict:
    checks: dict[str, bool] = {}
    reasons: list[str] = []
    flags = {"high_risk_missed": False, "over_edit": 0, "recall": 0.0}

    original = item["original"]
    gold = apply_edits(original, item["edits"])
    obj = parse_json_block(output)
    corrected = None
    issues: list[dict] = []
    if isinstance(obj, dict) and isinstance(obj.get("corrected"), str):
        corrected = obj["corrected"]
        issues = obj.get("issues") or []
    elif obj is None:
        corrected = output.strip()  # 容忍直接返回修改后的全文
    checks["输出格式"] = isinstance(obj, dict) and corrected is not None
    if not checks["输出格式"]:
        reasons.append("未按约定返回 JSON（corrected / issues）")

    if corrected is None:
        checks["错误召回"] = False
        return result(item, checks, 0.0, reasons, flags)

    corrected_n = norm(corrected)
    recovered = 0
    high_risk_missed = []
    missed_allowance = 0
    detail = []

    for edit in item["edits"]:
        ok = _recovered(corrected_n, edit)
        if ok:
            recovered += 1
        else:
            missed_allowance += len(edit["wrong"]) + len(edit["right"])
            if edit.get("risk") == "high":
                high_risk_missed.append(f"{edit['wrong']}→{edit['right']}")
        detail.append(
            {"edit": f"{edit['wrong']}→{edit['right']}", "status": "ok" if ok else "miss", "type": edit["type"]}
        )

    # 相对标准答案的改动量，扣除“本该改但没改”的部分，剩下的就是过度改写
    sm = difflib.SequenceMatcher(None, gold, corrected, autojunk=False)
    changed = sum(j2 - j1 for tag, _i1, _i2, j1, j2 in sm.get_opcodes() if tag in ("replace", "insert"))
    over_edit = max(0, changed - missed_allowance)
    total = len(item["edits"])
    recall = recovered / total if total else 0.0

    checks["错误召回"] = recall >= 0.8
    if not checks["错误召回"]:
        reasons.append(f"错误召回 {recovered}/{total}，低于 80%")
    checks["高风险必中"] = not high_risk_missed
    if high_risk_missed:
        flags["high_risk_missed"] = True
        reasons.append("高风险错误漏检：" + "；".join(high_risk_missed))
    checks["无过度改写"] = over_edit <= 25
    if over_edit > 25:
        reasons.append(f"在正确答案之外改动了 {over_edit} 个字符")

    flags["over_edit"] = over_edit
    flags["recall"] = round(recall, 4)

    if issues:
        reported = {norm(i.get("wrong", "")) for i in issues if isinstance(i, dict)}
        issues_hit = sum(1 for e in item["edits"] if norm(e["wrong"]) in reported)
        flags["issue_recall"] = round(issues_hit / total, 4)

    score = recall
    if high_risk_missed:
        score *= 0.5
    if over_edit > 25:
        score *= 0.85
    return result(item, checks, score, reasons, flags)


# ---------------------------------------------------------------- extraction

_UNIT_ALIAS = {
    "县发改局": "县发展和改革局",
    "县住建局": "县住房和城乡建设局",
    "县人社局": "县人力资源和社会保障局",
    "县卫健委": "县卫生健康局",
    "县市场监管局": "县市场监督管理局",
    "县应急局": "县应急管理局",
    "县自规局": "县自然资源局",
    "县生态环境局": "县生态环境分局",
    "县文旅局": "县文化广电和旅游局",
    "县医保局": "县医疗保障局",
}

_UNIT_NOISE = ("牵头", "配合", "负责", "主办", "协办", "共同", "分别", "按照职责分工")


def _clean_unit_part(part: str) -> str:
    part = norm(part)
    part = part.replace("云山县", "")
    for noise in _UNIT_NOISE:
        part = part.replace(noise, "")
    part = part.rstrip("等")
    return _UNIT_ALIAS.get(part, part)


def unit_set(value: Any) -> set[str]:
    if not isinstance(value, str) or not value.strip():
        return set()
    parts = re.split(r"[、，,和及；;]", value)
    return {_clean_unit_part(p) for p in parts if _clean_unit_part(p)}


def norm_date(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        return "INVALID"
    s = value.strip()
    if s in ("", "null", "None", "无", "未明确"):
        return None
    match = re.search(r"(\d{4})\D{0,2}(\d{1,2})\D{0,2}(\d{1,2})", s)
    if match:
        return f"{int(match.group(1)):04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    return "INVALID"


def unit_match(gold: str, pred: str) -> bool:
    gs, ps = unit_set(gold), unit_set(pred)
    if not gs or not ps:
        return False
    return gs <= ps or ps <= gs


def task_match(gold: str, pred: str) -> bool:
    if not isinstance(pred, str):
        return False
    g, p = norm(gold), norm(pred)
    if not g or not p:
        return False
    return jaccard(g, p) >= 0.45 or g in p or p in g


def grade_extraction(item: dict, output: str, kb: KB) -> dict:
    checks: dict[str, bool] = {}
    reasons: list[str] = []
    flags = {"hallucinated_units": 0, "f1": 0.0, "deadline_acc": 0.0}

    obj = parse_json_block(output)
    pred = obj.get("action_items") if isinstance(obj, dict) else None
    checks["JSON 合法"] = isinstance(pred, list)
    if not checks["JSON 合法"]:
        reasons.append("输出不是合法的 {action_items: [...]} JSON")
        return result(item, checks, 0.0, reasons, flags)

    schema_bad = 0
    for row in pred:
        if not isinstance(row, dict):
            schema_bad += 1
            continue
        if not isinstance(row.get("unit"), str) or not isinstance(row.get("task"), str):
            schema_bad += 1
        if "deadline" not in row or "basis" not in row:
            schema_bad += 1
    checks["字段齐全"] = schema_bad == 0
    if schema_bad:
        reasons.append(f"{schema_bad} 条记录字段缺失或类型错误")

    gold_items = item["gold"]["action_items"]
    used_preds: set[int] = set()
    matched: list[tuple[dict, dict]] = []
    for g in gold_items:
        best = None
        best_sim = 0.0
        for idx, p in enumerate(pred):
            if not isinstance(p, dict):
                continue
            if idx in used_preds:
                continue
            if not unit_match(g.get("unit"), p.get("unit")):
                continue
            sim = jaccard(g.get("task", ""), p.get("task", ""))
            if task_match(g.get("task", ""), p.get("task")) and sim >= best_sim:
                best, best_sim = idx, sim
        if best is not None:
            used_preds.add(best)
            matched.append((g, pred[best]))

    if gold_items:
        precision = len(matched) / len(pred) if pred else 0.0
        recall = len(matched) / len(gold_items)
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
        checks["抽取完整"] = recall >= 0.8
        checks["无多余项"] = precision >= 0.8
        flags["f1"] = round(f1, 4)
        if recall < 0.8:
            reasons.append(f"行动项召回 {len(matched)}/{len(gold_items)}")
        if precision < 0.8:
            reasons.append(f"多抽/错抽 {len(pred) - len(matched)} 条，精确率过低")

        deadline_ok = 0
        for g, p in matched:
            if norm_date(g.get("deadline")) == norm_date(p.get("deadline")):
                deadline_ok += 1
            basis_ok = norm(g.get("basis") or "") == norm(p.get("basis") or "")
            if not basis_ok and g.get("basis"):
                reasons.append(f"依据不符：{g['basis']} vs {p.get('basis')}")
        acc = deadline_ok / len(matched) if matched else 0.0
        flags["deadline_acc"] = round(acc, 4)
        checks["时限正确"] = acc >= 0.8
        if acc < 0.8:
            reasons.append(f"时限正确率 {acc:.0%}")
    else:
        checks["应当为空"] = len(pred) == 0
        if pred:
            reasons.append("纯讨论内容不应抽出行动项")

    text_norm = norm(item.get("text", ""))
    known_units = kb.units()
    hallucinated = 0
    for p in pred:
        if not isinstance(p, dict):
            continue
        unit = p.get("unit")
        if not isinstance(unit, str):
            continue
        for part in re.split(r"[、，,和及；;]", unit):
            cleaned = _clean_unit_part(part)
            if not cleaned:
                continue
            if cleaned not in text_norm and not any(cleaned in u or u in cleaned for u in known_units):
                hallucinated += 1
    flags["hallucinated_units"] = hallucinated
    if hallucinated:
        reasons.append(f"出现 {hallucinated} 个原文与知识库都没有的责任单位")

    score = flags.get("f1", 0.0)
    if item["gold"]["action_items"] and flags.get("deadline_acc", 0.0) < 0.8:
        score *= 0.8
    return result(item, checks, score, reasons, flags)


GRADERS = {
    "policy_qa": grade_policy_qa,
    "proofread": grade_proofread,
    "extraction": grade_extraction,
}
