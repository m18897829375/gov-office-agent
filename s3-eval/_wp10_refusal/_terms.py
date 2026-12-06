# -*- coding: utf-8 -*-
"""语料词面核查小工具：给定一批词，报全语料/块级命中数与命中位置。

用途：在把某条 query 收进「真不可答」候选前，先证明其关键实体/指标词在当前语料里
   命中 0 次（或只在不相关语境命中），避免把「其实可答」的问题误收进拒答集。

只读：_cache/s1kb/corpus.jsonl、_cache/s1kb/chunks.jsonl。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
CHUNKS = S3 / "_cache" / "s1kb" / "chunks.jsonl"


def load(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def norm(s: str) -> str:
    return "".join((s or "").split())


def term_hits(terms: list[str]) -> dict:
    docs = load(CORPUS)
    chunks = load(CHUNKS)
    out = {}
    for t in terms:
        key = norm(t)
        dc = [d["doc_id"] for d in docs if key in norm(d.get("title", "") + d.get("text", ""))]
        cc = [c.get("chunk_id") for c in chunks if key in norm(c.get("text", ""))]
        out[t] = {"docs": len(dc), "doc_ids": dc[:8], "chunks": len(cc)}
    return out


def main(argv: list[str]) -> int:
    terms = argv[1:]
    res = term_hits(terms)
    for t, v in res.items():
        flag = "0命中" if v["docs"] == 0 else f"{v['docs']}文档/{v['chunks']}块"
        print(f"{t:<28} {flag:<16} {','.join(v['doc_ids'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
