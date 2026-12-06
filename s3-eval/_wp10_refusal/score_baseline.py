# -*- coding: utf-8 -*-
"""对照实验（CPU）：可答 query 的 top-1 相似度 vs 真不可答候选的 top-1 相似度。

目的：说明「用绝对相似度阈值判可答性」不可行——不可答的问题一样会检索到高分近似块。
只读 + 本地 bge（CPU），不占 GPU。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(S3 / "rag_arms"))
import arm_lightrag as A  # noqa: E402

EVAL100 = S3 / "_wp7_e198" / "eval-100" / "eval-100-set.jsonl"
N_ANSWERABLE = 12


def load(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def main() -> int:
    items = [r for r in load(EVAL100) if "不可" not in (r.get("sub_scenario") or "")]
    # 均匀抽样，覆盖面广
    step = max(1, len(items) // N_ANSWERABLE)
    sample = items[::step][:N_ANSWERABLE]
    b = A._backend()
    ans = []
    for it in sample:
        res = b.search(it["query"], pool=5, keep=5)
        ans.append({"id": it["id"], "query": it["query"],
                    "max_score": max([r["score"] for r in res], default=None),
                    "top1_title": (res[0]["title"] if res else "")[:40]})
    unr = load(HERE / "retrieval-evidence.jsonl")
    a_scores = sorted(x["max_score"] for x in ans if x["max_score"] is not None)
    u_scores = sorted(r["max_score"] for r in unr)
    print(f"可答样本 n={len(a_scores)}  top1 相似度 min={a_scores[0]:.3f} "
          f"p50={a_scores[len(a_scores)//2]:.3f} max={a_scores[-1]:.3f}")
    print(f"不可答样本 n={len(u_scores)} top1 相似度 min={u_scores[0]:.3f} "
          f"p50={u_scores[len(u_scores)//2]:.3f} max={u_scores[-1]:.3f}")
    out = {"answerable_sample": ans,
           "answerable_scores": a_scores, "unanswerable_scores": u_scores,
           "note": "同一检索器（naive 向量 top-5）的最大相似度；两组分布重叠 → 不能靠阈值判可答性"}
    (HERE / "score-baseline.json").write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n",
                                              encoding="utf-8")
    print("->", HERE / "score-baseline.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
