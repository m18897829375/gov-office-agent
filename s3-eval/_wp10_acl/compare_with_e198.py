# -*- coding: utf-8 -*-
"""WP10 GPU 段与 E198 的可比性核对：同样 10 条，检索条数 / 片长是否一致。

E198 产物：`runs/s1-rag-lightrag/<id>/meta.json`（history，无 ACL）
本轮产物：`_wp10_acl/runs/<id>/meta.json`（eval_acl，全 public）

    python _wp10_acl/compare_with_e198.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
OLD = S3 / "runs" / "s1-rag-lightrag"
NEW = HERE / "runs"

IDS = ["s1-real-0015", "s1-real-0067", "s1-real-0001", "s1-real-0002", "s1-real-0003",
       "s1-real-0004", "s1-real-0005", "s1-real-0006", "s1-real-0007", "s1-real-0008"]


def main() -> int:
    rows, same_retrieval = [], 0
    for i in IDS:
        nf = NEW / i / "meta.json"
        if not nf.exists():
            print(f"{i}: 本轮无产物")
            continue
        m = json.loads(nf.read_text(encoding="utf-8"))
        tf = NEW / i / "trajectory.json"
        tj = json.loads(tf.read_text(encoding="utf-8")) if tf.exists() else {}
        m.setdefault("retrieved_chars", tj.get("retrieved_chars"))
        of = OLD / i / "meta.json"
        mo = json.loads(of.read_text(encoding="utf-8")) if of.exists() else {}
        rec = {"id": i, "old": bool(mo),
               "prefetch": [mo.get("prefetch_n"), m.get("prefetch_n")],
               "retrieved_chars": [mo.get("retrieved_chars"), m.get("retrieved_chars")],
               "n_search": [mo.get("n_search"), m.get("n_search")],
               "acl_drop": m["acl_stats"]["n_dropped"], "run_class": m["run_class"],
               "final_chars": [mo.get("final_chars"), m.get("final_chars")]}
        # 检索前段（prefetch_n）是 ACL 唯一可能影响的地方：必须逐条相同。
        # retrieved_chars 会被「模型自己补查了几次」放大，n_search 不同时不算差异。
        same_prefetch = bool(mo) and rec["prefetch"][0] == rec["prefetch"][1]
        same_chars = (rec["retrieved_chars"][0] == rec["retrieved_chars"][1]
                      or rec["n_search"][0] != rec["n_search"][1])
        if same_prefetch and same_chars:
            same_retrieval += 1
        rows.append(rec)
        mark = "=" if (same_prefetch and same_chars) else "≠"
        print(f"{mark} {i:14s} prefetch {rec['prefetch'][0]} -> {rec['prefetch'][1]}   "
              f"retrieved_chars {rec['retrieved_chars'][0]} -> {rec['retrieved_chars'][1]}   "
              f"n_search {rec['n_search'][0]}->{rec['n_search'][1]}   "
              f"acl_drop={rec['acl_drop']} {rec['run_class']}")
    have_old = [r for r in rows if r["old"]]
    print(f"\n与 E198 检索完全一致：{same_retrieval}/{len(have_old)} 条"
          f"（{len(rows) - len(have_old)} 条在 E198 里没有同 id 产物）")
    print(f"本轮 10 条 ACL 丢弃合计：{sum(r['acl_drop'] for r in rows)}（预期 0）")
    (HERE / "evidence" / "gpu-vs-e198.json").write_text(
        json.dumps({"rows": rows, "same_retrieval": same_retrieval,
                    "with_old": len(have_old)}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    return 0 if same_retrieval == len(have_old) else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
