# -*- coding: utf-8 -*-
"""W3-4 拒答集扩编 · 不可答性验证器（可复算）

两段验证，都不改任何既有文件：

  phase=lexical   纯词面：在 2241 条 chunk 上找「可支撑片段」。
                  可支撑片段 = 同时命中 support_groups 每一组的 chunk（组内任一词命中即可）。
                  支撑数 0 → 词面口径下无任何片段能同时满足「主要实体 + 诉求」。
  phase=retrieval 检索：复用 rag_arms/arm_lightrag（本地 bge-small-zh-v1.5，naive 向量模式，
                  **纯 CPU**，不占 GPU），对每条取 top-5 块（pool=5, keep=5），
                  并把 top-5 摘要落表供人工抽检。

用法：
  python _wp10_refusal/verify_unanswerable.py --phase lexical
  python _wp10_refusal/verify_unanswerable.py --phase retrieval
  python _wp10_refusal/verify_unanswerable.py --phase all

产物：
  _wp10_refusal/lexical-support.jsonl     每条 query 的可支撑片段（含 doc/chunk 定位）
  _wp10_refusal/retrieval-evidence.jsonl  每条 query 的 top-5 检索证据
  _wp10_refusal/unanswerable-30.jsonl     通过验证的候选（final）
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
CHUNKS = S3 / "_cache" / "s1kb" / "chunks.jsonl"
SPEC = HERE / "candidates-spec.json"


def load_jsonl(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def norm(s: str) -> str:
    return "".join((s or "").split())


def load_spec() -> dict:
    return json.loads(SPEC.read_text(encoding="utf-8"))


def supporting_chunks(chunks: list[dict], groups: list[list[str]]) -> list[dict]:
    """同时命中每一组（组内任一词）的 chunk。"""
    hit = []
    for c in chunks:
        text = norm(c.get("title", "") + "\n" + c.get("text", ""))
        ok = True
        detail = []
        for g in groups:
            matched = [t for t in g if norm(t) in text]
            if not matched:
                ok = False
                break
            detail.append(matched)
        if ok:
            hit.append({"chunk_id": c["chunk_id"], "doc_id": c["doc_id"],
                        "title": c.get("title", ""), "matched": detail,
                        "text": (c.get("text") or "")[:300]})
    return hit


def term_counts(chunks: list[dict], groups: list[list[str]]) -> list[dict]:
    out = []
    for g in groups:
        out.append({t: sum(1 for c in chunks if norm(t) in norm(c.get("title", "") + c.get("text", "")))
                    for t in g})
    return out


def phase_lexical(spec: dict) -> list[dict]:
    chunks = load_jsonl(CHUNKS)
    docs = load_jsonl(CORPUS)
    print(f"[lexical] chunks={len(chunks)} docs={len(docs)}", flush=True)
    rows = []
    for cand in spec["candidates"]:
        sup = supporting_chunks(chunks, cand["support_groups"])
        rows.append({
            "id": cand["id"], "category": cand["category"], "query": cand["query"],
            "support_groups": cand["support_groups"],
            "term_chunk_counts": term_counts(chunks, cand["support_groups"]),
            "support_count": len(sup),
            "supporting": sup,
            "lexical_verdict": "no_support" if not sup else "HAS_SUPPORT",
        })
    out = HERE / "lexical-support.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    bad = [r["id"] for r in rows if r["support_count"]]
    print(f"[lexical] {len(rows)} 条；有支撑 {len(bad)} 条 {bad}")
    for r in rows:
        if r["support_count"]:
            print("  !", r["id"], r["query"][:40], "support=", r["support_count"],
                  [s["chunk_id"] for s in r["supporting"]][:5])
    print(f"[lexical] -> {out}")
    return rows


def phase_retrieval(spec: dict, lexical: dict[str, dict]) -> list[dict]:
    sys.path.insert(0, str(S3 / "rag_arms"))
    import arm_lightrag as A  # noqa: E402

    try:
        b = A._backend()
    except Exception as exc:  # noqa: BLE001
        msg = str(exc)
        if "WorkingDirectoryInUseError" in type(exc).__name__ or "already claimed" in msg:
            print("[retrieval] 检索工作区被其他进程占用（_cache/s1kb/lightrag 是单进程独占的 JSON 存储）。\n"
                  "            例如 _wp10_acl 的 GPU 段正在跑时就会占锁。等它结束再重跑本阶段即可。\n"
                  f"            {msg[:160]}")
            return []
        raise
    print(f"[retrieval] mode_effective={b.mode_effective} graph_nodes={b.graph_nodes} "
          f"model_ready={getattr(b, 'ready', None)}", flush=True)
    rows = []
    t_all = time.time()
    for i, cand in enumerate(spec["candidates"], 1):
        t0 = time.time()
        try:
            res = b.search(cand["query"], pool=5, keep=5)
            err = ""
        except Exception as exc:  # noqa: BLE001
            res, err = [], f"{type(exc).__name__}: {exc}"
        els = round((time.time() - t0) * 1000, 1)
        top = []
        for r in res:
            top.append({
                "rank": r.get("rank_vec"),
                "chunk_id": r.get("chunk_id"),
                "doc_id": r.get("doc_id"),
                "title": r.get("title"),
                "score": r.get("score"),
                "snippet": (r.get("snippet") or "")[:200],
            })
        rows.append({
            "id": cand["id"], "category": cand["category"], "query": cand["query"],
            "support_groups": cand["support_groups"],
            "lexical_support_count": lexical.get(cand["id"], {}).get("support_count"),
            "top5": top, "max_score": max([t["score"] for t in top], default=None),
            "elapsed_ms": els, "error": err,
        })
        print(f"  [{i}/{len(spec['candidates'])}] {cand['id']} {els}ms "
              f"top1={top[0]['title'][:24] if top else '-'} score={top[0]['score'] if top else None}",
              flush=True)
    out = HERE / "retrieval-evidence.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"[retrieval] {len(rows)} 条，总耗时 {time.time() - t_all:.1f}s -> {out}")
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["lexical", "retrieval", "all"], default="all")
    a = ap.parse_args()
    spec = load_spec()
    lexical: dict[str, dict] = {}
    if a.phase in ("lexical", "all"):
        for r in phase_lexical(spec):
            lexical[r["id"]] = r
    else:
        p = HERE / "lexical-support.jsonl"
        if p.exists():
            lexical = {r["id"]: r for r in load_jsonl(p)}
    if a.phase in ("retrieval", "all"):
        phase_retrieval(spec, lexical)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
