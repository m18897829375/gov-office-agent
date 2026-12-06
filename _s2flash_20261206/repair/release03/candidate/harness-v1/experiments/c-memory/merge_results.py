#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把各臂的逐轮结果合并成最终 results.json（含中位数、不可用臂、补充测量）。"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results"

ARMS_ORDER = ["A1_selfbuilt_bm25", "A2_selfbuilt_embedding", "B_mem0", "C_graphiti"]
FILE_PREFIX = {"selfbuilt": "A1_selfbuilt_bm25", "selfbuilt_embed": "A2_selfbuilt_embedding", "mem0": "B_mem0"}


def median_of(rounds: list[dict], path: str):
    vals = []
    for r in rounds:
        cur = r
        for part in path.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if isinstance(cur, (int, float)):
            vals.append(cur)
        elif cur is None:
            return None
    return round(statistics.median(vals), 4) if vals else None


def main() -> int:
    out: dict = {"arms": {}, "data_sha256": {}, "notes": []}
    sha = (HERE / "data" / "sha256.txt").read_text(encoding="utf-8").strip().splitlines()
    for line in sha:
        h, name = line.split()
        out["data_sha256"][name] = h

    by_arm: dict[str, list[dict]] = {}
    for p in sorted(RESULTS.glob("arm-*-r*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        by_arm.setdefault(rec["arm"], []).append(rec)

    for key, label in FILE_PREFIX.items():
        rounds = by_arm.get(key)
        if not rounds:
            continue
        out["arms"][label] = {
            "status": "ok",
            "rounds": len(rounds),
            "median": {
                "recall_synonym": median_of(rounds, "recall_synonym.rate"),
                "recall_cross_session": median_of(rounds, "recall_cross_session.rate"),
                "conflict_detection": median_of(rounds, "conflict_detection.rate"),
                "conflict_correct": median_of(rounds, "conflict_correct.rate"),
                "forgotten_false_recall": median_of(rounds, "forgotten_false_recall.rate"),
                "tenant_violations": median_of(rounds, "tenant_violations.count"),
                "recall_p50_ms": median_of(rounds, "latency_ms.recall_p50"),
                "recall_p95_ms": median_of(rounds, "latency_ms.recall_p95"),
                "write_p95_ms": median_of(rounds, "latency_ms.write_p95"),
                "tokens": median_of(rounds, "tokens"),
            },
            "raw_rounds": rounds,
        }

    out["arms"]["C_graphiti"] = {
        "status": "unavailable",
        "reason": "需要图数据库（Neo4j/FalkorDB/Kuzu）；本机无 Docker 且禁止安装系统包；未安装 graphiti-core，未运行任何查询",
    }

    sample = RESULTS / "mem0-infer-sample.json"
    if sample.exists():
        out["mem0_infer_true_sample"] = json.loads(sample.read_text(encoding="utf-8"))

    out["notes"] = [
        "A1 = 纯 BM25（零依赖）；A2 = BM25 + 本地 bge-small-zh-v1.5（512 维，CPU）；B = mem0ai 2.2.1（infer=False，向量存储+检索）",
        "Mem0 的 infer=True（LLM 抽取/去重）另行 5 条抽样测量，见 mem0_infer_true_sample",
        "Mem0 不暴露冲突计数（conflict_detection 记 0/不可用），冲突处理正确率按“召回新版”统计",
        "租户隔离：四臂均按 tenant 过滤；Mem0 用 user_id 隔离，自研用 tenant_id 硬过滤",
        "数据集为合成数据（50 事实 / 34 查询），见 data/ 与 sha256",
    ]
    (RESULTS / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v.get("median", v.get("status")) for k, v in out["arms"].items()}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
