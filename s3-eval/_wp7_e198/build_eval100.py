# -*- coding: utf-8 -*-
"""WP7：生成 GPU 段的工作副本 eval-100-set.jsonl（派生文件，只放 _wp7_e198/eval-100/）。

- 73 条现有 + 27 条候选，字段与正式集一致；
- 拒答集的 5 条统一标 `sub_scenario=不可回答`（其中 2 条候选为 WP7 重标，带 wp7_relabel
  标记；3 条本就是该标注）——这是 score_s1_eval_v2.py 的 is_unans 判据所需；
- 其余 95 条标签原样，用于 r_citation / faithfulness 的主口径。

**不写入、不修改 s1-eval-set-v1.jsonl**。
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parent
EVAL = OUT / "eval-100"
EVAL.mkdir(parents=True, exist_ok=True)

REFUSAL = {"s1-real-0006", "s1-real-0013", "s1-real-0014",
           "s1-prop-0002", "s1-prop-0010"}


def main() -> int:
    rows = [json.loads(l) for l in (OUT / "s1-100-candidates.jsonl")
            .read_text("utf-8").splitlines() if l.strip()]
    out = []
    for r in rows:
        d = dict(r)
        d["role"] = r.get("role", "existing")
        if r["id"] in REFUSAL and r["sub_scenario"] != "不可回答":
            d["wp7_relabel"] = {
                "from": r["sub_scenario"], "to": "不可回答",
                "reason": "WP7 拒答集（_wp7_e198/unanswerable.jsonl）判为真不可答："
                          "答案核心为本地经办细节（网点/电话/入口路径），公开材料不载",
            }
            d["sub_scenario"] = "不可回答"
        out.append(d)

    p = EVAL / "eval-100-set.jsonl"
    p.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in out) + "\n",
                 encoding="utf-8")
    man = {
        "generated_at": "2026-11-30",
        "items": str(p.relative_to(OUT.parent)),
        "n": len(out),
        "n_existing": sum(1 for x in out if x["role"] == "existing"),
        "n_proposed": sum(1 for x in out if x["role"] == "proposed"),
        "refusal_ids": sorted(REFUSAL),
        "n_answerable": len(out) - len(REFUSAL),
        "relabeled": [x["id"] for x in out if "wp7_relabel" in x],
        "note": "派生工作副本；正式集 s1-eval-set-v1.jsonl 未被改动",
    }
    (EVAL / "eval-100-manifest.json").write_text(
        json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(man, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
