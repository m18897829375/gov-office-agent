# -*- coding: utf-8 -*-
"""W3-2 索引扩编 · 第 3 步：召回验证（不占 GPU，纯 CPU 向量检索）。

对 100 条 eval-100-set-v2 的 query，在指定 LightRAG 工作目录上取向量 top-20，
再统计 top-3 / top-5 是否召回金标文件（doc_id 命中）与金标切片（gold snippet 命中）。

    python _wp10_index/verify_recall.py --store _wp10_index/index-old/lightrag --tag old
    python _wp10_index/verify_recall.py --store _wp10_index/index/lightrag      --tag new

输出：
  _wp10_index/verify/recall-{tag}.jsonl      逐条 top-20（含 chunk 原文）
  _wp10_index/verify/summary-{tag}.json     分档汇总

口径（与 rag_arms/arm_lightrag.py 一致）：
  * mode=naive（图谱为空，等价历史基线）；query 侧加 bge 检索指令；
  * 相似度 = LightRAG chunks_vdb 返回序（余弦降序）；
  * 金标文件 = citation-evidence 的 doc_id（rebuilt）/ additions-manifest 的 w10 doc_id（needs）；
  * 金标切片 = citation-evidence 的 quote，按「去空白归一」在召回块原文里子串命中。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

S3 = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
GOLD = S3 / "_wp10_gold"
OUTDIR = HERE / "verify"

sys.path.insert(0, str(S3 / "_cache" / "s1kb"))
sys.path.insert(0, str(GOLD))

import goldlib as G  # noqa: E402

EMB_MODEL = "BAAI/bge-small-zh-v1.5"
EMB_DIM = 512
EMB_MAX_TOKENS = 512
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："
POOL = 20          # 候选池（top-20 内统计@3/@5）
MIN_COS = 0.2


def bge_snapshot() -> str:
    root = Path(os.environ["USERPROFILE"]).joinpath(
        r".cache\huggingface\hub\models--BAAI--bge-small-zh-v1.5\snapshots"
    )
    for d in root.iterdir():
        if d.is_dir() and (d / "config.json").exists():
            return str(d)
    raise RuntimeError("local bge snapshot not found")


# ---------------------------------------------------------------- 金标与映射
def load_gold() -> tuple[dict, dict]:
    """返回 (items, gold_by_id)。

    gold_by_id[id] = {tier, rows:[{doc_id,url,title,quote,article}], needs_doc_id}
    """
    items = [
        json.loads(l)
        for l in (GOLD / "eval-100-set-v2.jsonl").read_text("utf-8").splitlines()
        if l.strip()
    ]
    ev = [
        json.loads(l)
        for l in (GOLD / "citation-evidence.jsonl").read_text("utf-8").splitlines()
        if l.strip()
    ]
    man = json.loads((HERE / "additions-manifest.json").read_text("utf-8"))
    url2doc, ev2doc = {}, {}
    for d in man["docs"]:
        url2doc[d["url"]] = d["doc_id"]
        for eid in d["evidence_ids"]:
            ev2doc[eid] = d["doc_id"]

    by: dict[str, dict] = {}
    for r in ev:
        by.setdefault(r["id"], {"tier": r["tier"], "rows": [], "needs_doc_id": None})
        by[r["id"]]["rows"].append(
            {
                "doc_id": r.get("doc_id"),
                "url": r.get("source_url") or "",
                "file": r.get("file") or "",
                "quote": r.get("quote") or "",
                "article": r.get("article") or "",
                "page_substitute": bool(r.get("page_substitute")),
            }
        )
    for iid, d in by.items():
        if d["tier"] == "needs_corpus_add":
            d["needs_doc_id"] = ev2doc.get(iid) or url2doc.get(d["rows"][0]["url"])
        d["gold_doc_ids"] = sorted(
            {x["doc_id"] for x in d["rows"] if x["doc_id"]}
            | ({d["needs_doc_id"]} if d["needs_doc_id"] else set())
        )
        d["gold_urls"] = sorted({x["url"] for x in d["rows"] if x["url"]})
        d["gold_titles"] = sorted({x["file"] for x in d["rows"] if x["file"]})
        d["gold_quotes"] = [x["quote"] for x in d["rows"] if x["quote"]]
    return items, by


# -------------------------------------------------------------------- 检索
async def run(store: Path, tag: str, pool: int, limit: int = 0) -> int:
    from lightrag import LightRAG, QueryParam
    from lightrag.utils import EmbeddingFunc
    from sentence_transformers import SentenceTransformer

    items, gold = load_gold()
    if limit:
        items = items[:limit]
    model = SentenceTransformer(bge_snapshot(), device="cpu")

    async def embed_func(texts):
        if isinstance(texts, str):
            texts = [texts]
        return model.encode(
            [QUERY_INSTRUCTION + t for t in texts],
            normalize_embeddings=True,
            convert_to_numpy=True,
            batch_size=8,
        )

    async def _llm(*a, **k):  # naive 模式不会调用
        raise RuntimeError("LLM disabled")

    rag = LightRAG(
        working_dir=str(store),
        llm_model_func=_llm,
        llm_model_name="moe-a3b",
        llm_model_max_async=1,
        embedding_func=EmbeddingFunc(
            embedding_dim=EMB_DIM,
            max_token_size=EMB_MAX_TOKENS,
            func=embed_func,
            model_name=EMB_MODEL,
        ),
        embedding_func_max_async=1,
        cosine_better_than_threshold=MIN_COS,
    )
    t0 = time.time()
    await rag.initialize_storages()
    print(f"[init] {store} {time.time()-t0:.1f}s", flush=True)

    # sidecar：chunk_id -> meta
    meta_by_chunk, meta_by_text = {}, {}
    sc = store / "_chunk_meta.jsonl"
    if sc.exists():
        for line in sc.read_text("utf-8").splitlines():
            if not line.strip():
                continue
            m = json.loads(line)
            rec = {
                "doc_id": m.get("doc_id", ""),
                "title": m.get("title", ""),
                "source_url": m.get("source_url", ""),
                "doc_type": m.get("doc_type", ""),
            }
            meta_by_chunk[m.get("chunk_id", "")] = rec
            meta_by_text[m.get("text", "")] = rec
    print(f"[sidecar] chunks={len(meta_by_chunk)}", flush=True)

    OUTDIR.mkdir(parents=True, exist_ok=True)
    out_p = OUTDIR / f"recall-{tag}.jsonl"
    n_hit_file = {1: 0, 3: 0, 5: 0}
    n_hit_quote = {1: 0, 3: 0, 5: 0}
    per_tier: dict[str, dict] = {}
    t1 = time.time()
    with out_p.open("w", encoding="utf-8") as f:
        for k, it in enumerate(items, 1):
            iid = it["id"]
            q = it.get("query") or ""
            g = gold.get(iid, {"rows": [], "gold_doc_ids": [], "gold_quotes": []})
            res = await rag.aquery_data(
                q,
                param=QueryParam(
                    mode="naive", top_k=pool, chunk_top_k=pool, enable_rerank=False
                ),
            )
            chunks = ((res or {}).get("data") or {}).get("chunks") or []
            hits = []
            for pos, c in enumerate(chunks[:pool], 1):
                content = c.get("content") or ""
                cid = c.get("chunk_id") or ""
                meta = meta_by_chunk.get(cid) or meta_by_text.get(content) or {}
                if not meta:
                    fp = c.get("file_path") or ""
                    meta = {"doc_id": "", "title": fp, "source_url": fp, "doc_type": ""}
                flat = G.flat(content)
                hits.append(
                    {
                        "rank": pos,
                        "chunk_id": cid,
                        "doc_id": meta.get("doc_id", ""),
                        "title": meta.get("title", ""),
                        "url": meta.get("source_url", ""),
                        "score": c.get("score"),
                        "file_hit": meta.get("doc_id", "") in (g.get("gold_doc_ids") or []),
                        "quote_hit": any(G.flat(qq) and G.flat(qq) in flat for qq in (g.get("gold_quotes") or [])),
                        "text": content,
                    }
                )
            first_file = next((h["rank"] for h in hits if h["file_hit"]), 0)
            first_quote = next((h["rank"] for h in hits if h["quote_hit"]), 0)
            rec = {
                "id": iid,
                "tier": g.get("tier"),
                "query": q,
                "gold_doc_ids": g.get("gold_doc_ids"),
                "gold_urls": g.get("gold_urls"),
                "gold_titles": g.get("gold_titles"),
                "n_gold_rows": len(g.get("rows") or []),
                "first_file_rank": first_file,
                "first_quote_rank": first_quote,
                "file_hit@1": bool(first_file and first_file <= 1),
                "file_hit@3": bool(first_file and first_file <= 3),
                "file_hit@5": bool(first_file and first_file <= 5),
                "quote_hit@1": bool(first_quote and first_quote <= 1),
                "quote_hit@3": bool(first_quote and first_quote <= 3),
                "quote_hit@5": bool(first_quote and first_quote <= 5),
                "mode_effective": "naive",
                "hits": hits,
            }
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            t = rec["tier"] or "unknown"
            d = per_tier.setdefault(t, {"n": 0, "file@1": 0, "file@3": 0, "file@5": 0,
                                        "quote@1": 0, "quote@3": 0, "quote@5": 0})
            d["n"] += 1
            for kk in (1, 3, 5):
                d[f"file@{kk}"] += int(rec[f"file_hit@{kk}"])
                d[f"quote@{kk}"] += int(rec[f"quote_hit@{kk}"])
                n_hit_file[kk] += int(rec[f"file_hit@{kk}"])
                n_hit_quote[kk] += int(rec[f"quote_hit@{kk}"])
            if k % 10 == 0:
                print(f"[{k}/{len(items)}] {iid} first_file={first_file} first_quote={first_quote}", flush=True)

    n = len(items)
    summary = {
        "tag": tag,
        "store": str(store),
        "n": n,
        "pool": pool,
        "mode": "naive",
        "query_instruction": QUERY_INSTRUCTION,
        "elapsed_s": round(time.time() - t1, 1),
        "overall": {
            "file@1": n_hit_file[1], "file@3": n_hit_file[3], "file@5": n_hit_file[5],
            "quote@1": n_hit_quote[1], "quote@3": n_hit_quote[3], "quote@5": n_hit_quote[5],
        },
        "per_tier": per_tier,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    (OUTDIR / f"summary-{tag}.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(json.dumps(summary, ensure_ascii=False, indent=1), flush=True)
    try:
        await rag.finalize_storages()
    except Exception as e:  # noqa: BLE001
        print("finalize warn:", e)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--pool", type=int, default=POOL)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    store = Path(a.store)
    if not store.is_absolute():
        store = (S3 / a.store).resolve()
    if not (store / "_chunk_meta.jsonl").exists():
        print(f"[warn] sidecar 缺失: {store / '_chunk_meta.jsonl'}", flush=True)
    return asyncio.run(run(store, a.tag, a.pool, a.limit))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
