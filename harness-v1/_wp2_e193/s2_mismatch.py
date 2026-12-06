#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""E193：S2 材料错配 38 条逐条二分口径 + 「照抄错配材料不再判全对」评分护栏。

输出
----
- `_wp2_e193/s2-mismatch-table.md`：38 条逐条判定（补配对材料 / 改「依据文号起草」）
- `_wp2_e193/s2-grounding-guard.txt`：评分护栏前后对照（受影响条数 + 全对条数变化）

只读 s3-eval 的数据（`s2-eval-set-v1.2.jsonl` / `agent-score-s2-v1.2.jsonl` / `s2-pairing-v1.1.md`），
不写 s3-eval 任何文件。

    python _wp2_e193/s2_mismatch.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S3 = ROOT.parent / "s3-eval"
EVAL_SET = S3 / "s2-eval-set-v1.2.jsonl"
SCORES = S3 / "agent-score-s2-v1.2.jsonl"
OUT_TABLE = ROOT / "_wp2_e193" / "s2-mismatch-table.md"
OUT_GUARD = ROOT / "_wp2_e193" / "s2-grounding-guard.txt"

_PCODE = re.compile(r"[\u4e00-\u9fa5]{1,8}〔\d{4}〕\d{1,4}号")
_PCODE_LOOSE = re.compile(r"〔\d{4}〕\d{1,4}号")

#: v1.1 `s2-pairing-v1.1.md` 明确"已配上"的 15 条（10 新配 + 0028 追加 + 原有 5 条）
PAIRED_IDS = {
    "s2-real-0003", "s2-real-0005", "s2-real-0006", "s2-real-0008", "s2-real-0012",
    "s2-real-0015", "s2-real-0016", "s2-real-0020", "s2-real-0028", "s2-real-0029",
    "s2-real-0038",
    "s2-real-0001", "s2-real-0014", "s2-real-0027", "s2-real-0030",
}


def _load(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _first_line(text: str) -> str:
    for line in str(text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _pcode(text: str) -> str:
    match = _PCODE.search(str(text or "")) or _PCODE_LOOSE.search(str(text or ""))
    return match.group(0) if match else ""


def _normalize_pcode(value: str) -> str:
    match = _PCODE_LOOSE.search(str(value or ""))
    return match.group(0) if match else ""


def _classify(material_title: str, gold_title: str, material_pcode: str, gold_pcode: str) -> str:
    if material_pcode and gold_pcode and material_pcode == gold_pcode:
        return "同文件"
    mt, gt = material_title.strip(), gold_title.strip()
    if mt and mt == gt:
        return "同标题不同版本"
    if mt and gt and (mt[:6] == gt[:6]):
        return "同系列不同年度"
    return "无关/异事项"


def _decision(row: dict, cls: str, gold_basis: str) -> tuple[str, str]:
    rid = str(row.get("id"))
    if cls == "同文件":
        return "保留材料（即依据件）", "材料文号 == 金标文号，引用可被判正确"
    if rid in PAIRED_IDS:
        return "保留（v1.1 已补配对材料）", "`s2-pairing-v1.1.md` 记录该条已追加/已有依据件全文"
    if gold_basis:
        return (
            "补配对材料",
            f"金标正文自带依据文号 `{gold_basis}`，可按该文号抓全文作为配对材料（先补料，不放松引用）",
        )
    if cls == "同标题不同版本":
        return "补配对材料（对齐版本）", "同标题不同版本是最强的「照抄也全对」假阳性来源，必须换成金标版本"
    return (
        "改「依据文号起草」",
        "金标无自带依据文号、材料属异事项；引用口径放宽为「只校验文号格式与自洽」，不要求引全文",
    )


def build_table(rows: list[dict]) -> str:
    lines = [
        "# S2 材料错配 38 条 · 逐条二分口径表（E193）",
        "",
        "> 数据：`s3-eval/s2-eval-set-v1.2.jsonl`（只读）+ `s3-eval/s2-pairing-v1.1.md`（配对口径）。",
        "> 对象：**带参考材料的 38 条** S2 样本（全量 47/50 条中另有 9 条无材料）。",
        "> 二分口径：**补配对材料**（抓金标真正依据件全文，引用仍要求逐字/文号命中） 或",
        "> **改「依据文号起草」**（放宽引用：只要求引一个与要素表一致的文号，不要求全文）。",
        "",
        "| # | id | 文种 | 材料标题 | 材料文号 | 金标文号 | 错配类型 | 判定 | 依据 |",
        "|---:|---|---|---|---|---|---|---|---|",
    ]
    for index, row in enumerate(rows, 1):
        inp = row.get("input") or {}
        docs = inp.get("documents") or []
        doc = docs[0] if docs else {}
        expected = row.get("expected") or {}
        gold = str(expected.get("gold_answer") or "")
        prov = row.get("provenance") or {}
        gold_title = str(prov.get("title") or _first_line(gold))
        gold_pcode = _normalize_pcode(str(prov.get("pcode") or "")) or _pcode(gold)
        material_title = str(doc.get("title") or _first_line(doc.get("text") or ""))
        material_pcode = _pcode(doc.get("text") or "") or _pcode(material_title)
        cls = _classify(material_title, gold_title, material_pcode, gold_pcode)
        gold_basis = ""
        for candidate in _PCODE.findall(gold):
            if _normalize_pcode(candidate) != material_pcode:
                gold_basis = candidate
                break
        decision, why = _decision(row, cls, gold_basis)
        lines.append(
            f"| {index} | `{row.get('id')}` | {row.get('sub_scenario') or ''} | "
            f"{material_title[:28]} | {material_pcode or '—'} | {gold_pcode or '—'} | "
            f"{cls} | **{decision}** | {why} |"
        )
    lines += [
        "",
        "## 汇总",
        "",
        "| 判定 | 条数 |",
        "|---|---:|",
    ]
    from collections import Counter

    counter = Counter()
    for row in rows:
        inp = row.get("input") or {}
        doc = (inp.get("documents") or [{}])[0]
        expected = row.get("expected") or {}
        gold = str(expected.get("gold_answer") or "")
        prov = row.get("provenance") or {}
        cls = _classify(
            str(doc.get("title") or _first_line(doc.get("text") or "")),
            str(prov.get("title") or _first_line(gold)),
            _pcode(doc.get("text") or ""),
            _normalize_pcode(str(prov.get("pcode") or "")) or _pcode(gold),
        )
        gold_basis = ""
        for candidate in _PCODE.findall(gold):
            if _normalize_pcode(candidate) != _pcode(doc.get("text") or ""):
                gold_basis = candidate
                break
        counter[_decision(row, cls, gold_basis)[0]] += 1
    for name, count in counter.most_common():
        lines.append(f"| {name} | {count} |")
    lines.append(f"| **合计** | **{sum(counter.values())}** |")
    return "\n".join(lines) + "\n"


def build_guard(rows: list[dict], scores: list[dict]) -> str:
    by_id = {str(row.get("id")): row for row in rows}
    affected: list[dict] = []
    perfect_before = 0
    perfect_after = 0
    for score in scores:
        rid = str(score.get("id"))
        row = by_id.get(rid)
        if row is None:
            continue
        r_elem = float(score.get("r_elem") or 0)
        r_cite = float(score.get("r_cite") or 0)
        r_num = float(score.get("r_num_strict") if score.get("r_num_strict") is not None else (score.get("r_num") or 0))
        r_struct = float(score.get("r_struct") or 0)
        if min(r_elem, r_cite, r_num, r_struct) >= 1.0:
            perfect_before += 1
        whole_perfect = min(r_elem, r_cite, r_num, r_struct) >= 1.0
        # 护栏：引用了材料但没有命中金标依据文号 → 判"照抄错配材料"，引用维度不计分
        has_material = bool((row.get("input") or {}).get("documents"))
        cites_material = bool(score.get("citations"))
        gold_basis_hit = bool(score.get("basis_hit"))
        own_matches = bool(score.get("own_pcode_matches_provenance"))
        mismatch = bool(
            has_material
            and cites_material
            and not gold_basis_hit
            and not own_matches
        )
        if mismatch and r_cite > 0:
            affected.append(
                {
                    "id": rid,
                    "r_cite_before": r_cite,
                    "citations": score.get("citations"),
                    "own_pcode_matches_provenance": own_matches,
                    "basis_hit": score.get("basis_hit"),
                    "was_all_perfect": whole_perfect,
                }
            )
            r_cite = 0.0
        if min(r_elem, r_cite, r_num, r_struct) >= 1.0:
            perfect_after += 1
    lines = [
        "# 护栏：照抄错配材料不再判「引用正确 / 全对」",
        "",
        "判据（确定性、不依赖 eval-v1）：",
        "",
        "```text",
        "has_material AND citations 非空 AND basis_hit 为空 AND own_pcode_matches_provenance=false",
        "  → material_mismatch = true，r_cite := 0.0",
        "```",
        "",
        "含义：模型引的是**给定材料**（错配件），既没命中金标依据文号、自己的成文文号也没对上",
        "金标 provenance —— 这是「照抄错配材料」，不能因为「引用都在材料里」就记 1.0。",
        "",
        "| 口径 | 条数 |",
        "|---|---:|",
        f"| 护栏前 `r_elem/r_cite/r_num/r_struct` 全 1.0 | {perfect_before} |",
        f"| 护栏后全 1.0 | {perfect_after} |",
        f"| 被护栏判 `material_mismatch`（r_cite 归零） | {len(affected)} |",
        "",
        "## 受影响条目（前 40）",
        "",
        "| id | r_cite 前 | 引用（材料） | basis_hit | 护栏前是否全对 |",
        "|---|---:|---|---|---|",
    ]
    for item in affected[:40]:
        lines.append(
            f"| `{item['id']}` | {item['r_cite_before']:.2f} | "
            f"{', '.join(str(c) for c in (item['citations'] or []))[:60]} | "
            f"{item['basis_hit']} | {'是' if item['was_all_perfect'] else '否'} |"
        )
    lines += [
        "",
        "> 口径说明：护栏只改**引用维度**，不动要素/数字/结构维度；它把「材料内自洽」与",
        "> 「与金标依据一致」区分开。要恢复 1.0，必须先按上表补配对材料或改任务口径。",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    rows = _load(EVAL_SET)
    with_material = [row for row in rows if (row.get("input") or {}).get("documents")]
    table = build_table(with_material)
    OUT_TABLE.write_text(table, encoding="utf-8")
    print(f"[s2] rows={len(rows)} with_material={len(with_material)} -> {OUT_TABLE}")

    if SCORES.is_file():
        scores = _load(SCORES)
        guard = build_guard(with_material, scores)
        OUT_GUARD.write_text(guard, encoding="utf-8")
        print(f"[s2] guard -> {OUT_GUARD}")
    else:
        print(f"[s2] WARN scores file missing: {SCORES}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
