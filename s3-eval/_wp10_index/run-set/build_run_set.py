# -*- coding: utf-8 -*-
"""WP10 / v2 复评：生成评分用派生集 `_wp10_index/run-set/eval-100-v2-run.jsonl`。

做什么（只改一处语义，原文件不动）：
  把每条的 `expected.required_citations` 换成 v2 的 `cite` 字符串
  （`《文件》第N条` 形式），原值保留在 `_v1_required_citations`。

为什么：`score_s1_eval_v2.py` 的引用白名单/召回读的是字符串 list
（`expected.required_citations`），而 v2 金标把它结构化成了 dict list。

只读来源：`_wp10_gold/eval-100-set-v2.jsonl`
产物：`_wp10_index/run-set/eval-100-v2-run.jsonl` + `run-set-manifest.json`
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

S3 = Path(__file__).resolve().parents[2]
SRC = S3 / "_wp10_gold" / "eval-100-set-v2.jsonl"
OUTD = Path(__file__).resolve().parent
DST = OUTD / "eval-100-v2-run.jsonl"


def main() -> int:
    rows = [json.loads(l) for l in SRC.read_text("utf-8").splitlines() if l.strip()]
    out, per_tier = [], Counter()
    for r in rows:
        d = json.loads(json.dumps(r))  # 深拷贝，绝不改原对象
        cites = d.get("required_citations_v2") or []
        v1 = d["expected"].get("required_citations") or []
        d["expected"]["required_citations"] = [c["cite"] for c in cites]
        d["_v1_required_citations"] = v1
        d["_runset"] = {
            "schema": "wp10-runset-v1",
            "source": "_wp10_gold/eval-100-set-v2.jsonl",
            "citation_source": "required_citations_v2[].cite",
            "note": "required_citations 已替换为 v2；原值在 _v1_required_citations；"
                    "v2 明细仍在 required_citations_v2",
        }
        per_tier[d["gold_tier_v2"]] += len(cites)
        out.append(d)

    DST.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in out) + "\n",
                   encoding="utf-8")
    n_cites = sum(len(x["expected"]["required_citations"]) for x in out)
    tiers = Counter(x["gold_tier_v2"] for x in out)
    man = {
        "generated_at": "2026-11-30",
        "source": str(SRC.relative_to(S3)),
        "output": str(DST.relative_to(S3)),
        "n_items": len(out),
        "n_citations": n_cites,
        "n_citations_by_tier": dict(per_tier),
        "n_items_by_tier": dict(tiers),
        "expected_from_gold_rebuild_check": {"rebuilt": 67, "needs_corpus_add": 56,
                                             "total": 123},
        "refusal_relabeled": [x["id"] for x in out if "不可" in x["sub_scenario"]],
        "note": "派生集只重写 required_citations；其余字段逐字保留",
    }
    (OUTD / "run-set-manifest.json").write_text(
        json.dumps(man, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(man, ensure_ascii=False, indent=1))
    ok = (len(out) == 100 and per_tier["rebuilt"] == 67
          and per_tier["needs_corpus_add"] == 56)
    print("ALIGN:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
