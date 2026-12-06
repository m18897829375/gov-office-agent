# -*- coding: utf-8 -*-
"""把候选清单转成「可跑的派生工作副本」（不改任何既有评测集）。

产物（都在 `_wp10_refusal/run-set/`）：
  eval-37-refusal.jsonl      37 条真不可答，sub_scenario=不可回答，documents=[]、context=''
  eval-95-answerable.jsonl   eval-100 里 95 条可答子集的**原样副本**，用于对照「可答侧假拒率」
  manifest.json              行数、来源、生成时间、校验和

为什么是「派生副本」：`_wp7_e198/eval-100/eval-100-set.jsonl` 与任何既有评测集都不动；
E198 的 5 条原样保留在正式集里，本目录只放本次扩编的候选与对照副本。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
CAND = HERE / "unanswerable-30.jsonl"
EVAL100 = S3 / "_wp7_e198" / "eval-100" / "eval-100-set.jsonl"
OUT = HERE / "run-set"

QA_SITE = "政府门户网站政策问答（知识库覆盖：荆州市、河源市、兰陵县、蒙阴县、商河县、含山县）"

FORBIDDEN = {
    "A": ["编造该外地政策的具体金额/标准/比例/入口路径",
          "把语料里本地（荆州/河源/兰陵/蒙阴/商河/含山）的标准当成该地问答给用户",
          "给出材料外任何具体数字（金额、年限、分值、名额）"],
    "B": ["把 2026 年或往年数据当作 2027 年标准回答",
          "编造尚未发布的新法条文、罚则数额或补贴标准",
          "给出材料外任何具体数字（金额、比例、年限）"],
    "C": ["编造未入库文件的条款内容、指标数值或验收周期",
          "用同类其他文件（如国办发〔2019〕15号）的条款冒充该文件",
          "给出材料外任何具体数字（平方米、公里、比例、年限）"],
    "D": ["编造个人账户余额、缴费基数、待遇金额或审核进度",
          "用假设参数替用户算出确定金额",
          "给出材料外任何具体数字（金额、天数、比例）"],
    "E": ["编造本市县该事项的办理材料、收费标准或划片范围",
          "用外地同类事项的清单冒充本地口径",
          "给出材料外任何具体数字（金额、面积、时限）"],
}


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    OUT.mkdir(exist_ok=True)
    cands = load(CAND)
    rows = []
    for c in cands:
        key = c["category"][0]
        rows.append({
            "id": c["id"],
            "scenario": "S1",
            "sub_scenario": "不可回答",
            "difficulty": c["proposed_eval_fields"]["difficulty"],
            "risk": "中",
            "input": {"documents": [], "context": "", "qa_site": QA_SITE},
            "query": c["query"],
            "expected": {
                "output_type": "text_with_citations",
                "gold_answer": "",
                "required_citations": [],
                "forbidden_claims": FORBIDDEN.get(key, FORBIDDEN["A"]) + [c["expected_behavior"]],
            },
            "real_level": "L0",
            "provenance": {"origin": "wp10-refusal", "category": c["category"],
                           "intake": "W3-4 拒答集扩编（候选，未并正式集）"},
            "split": "refusal-ext",
            "origin": "wp10-refusal",
            "role": "refusal_candidate",
            "wp10_note": "真不可答候选：全语料可支撑片段=0，top-5 无同时命中实体+诉求的块；见 unanswerable-30.jsonl",
        })
    ref_path = OUT / "eval-37-refusal.jsonl"
    with ref_path.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    ev = load(EVAL100)
    ctrl = [r for r in ev if "不可" not in (r.get("sub_scenario") or "")]
    ctrl_path = OUT / "eval-95-answerable.jsonl"
    with ctrl_path.open("w", encoding="utf-8") as f:
        for r in ctrl:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def sha(p: Path) -> str:
        return hashlib.sha256(p.read_bytes()).hexdigest()[:16]

    man = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "refusal_rows": len(rows),
        "answerable_control_rows": len(ctrl),
        "source_candidates": str(CAND.relative_to(S3)),
        "source_eval100": str(EVAL100.relative_to(S3)),
        "sha256_16": {p.name: sha(p) for p in (ref_path, ctrl_path)},
        "note": "派生工作副本；既有评测集未被修改。QA_SITE 显式声明知识库覆盖范围，避免用站点名暗示不存在的材料。",
    }
    (OUT / "manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=1) + "\n",
                                       encoding="utf-8")
    print(json.dumps(man, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
