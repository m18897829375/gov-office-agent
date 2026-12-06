# -*- coding: utf-8 -*-
"""W3-2 索引扩编 · 第 2 步：把「原 71 篇 + 新增 45 篇」重建成新 LightRAG 索引。

严格复用 `_cache/s1kb/build_vdb.py` 的灌库口径（向量模式、图谱关闭、bge-small-zh-v1.5
512d、tokenizer 计数、sidecar `_chunk_meta.jsonl`），只把产物目录换到本目录：

    _wp10_index/index/chunks-combined.jsonl   2241 + 新增 块
    _wp10_index/index/corpus-combined.jsonl   71 + 45 篇
    _wp10_index/index/lightrag/               LightRAG 工作目录（新索引）
    _wp10_index/index/_build_stats.json       规模/耗时

不改 `_cache/s1kb/lightrag`（原索引）与 `_wp3_e194/index/`。

用法：
  python _wp10_index/build_index.py            # 全量重建（默认：清空 index/lightrag 再灌）
  python _wp10_index/build_index.py --keep     # 不清空（增量 upsert，调试用）
  python _wp10_index/build_index.py --limit 50 # 冒烟
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

S3 = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
KB = S3 / "_cache" / "s1kb"
OUT = HERE / "index"
STORE = OUT / "lightrag"
CHUNKS_OUT = OUT / "chunks-combined.jsonl"
CORPUS_OUT = OUT / "corpus-combined.jsonl"
SIDECAR = STORE / "_chunk_meta.jsonl"

LLM_BASE = "http://127.0.0.1:6017/v1"
LLM_MODEL = "moe-a3b"
EMB_DIM = 512
EMB_MAX_TOKENS = 512

sys.path.insert(0, str(KB))
from build_corpus import drop_chrome, qa_chunks, reg_chunks, split_long  # noqa: E402


def bge_snapshot() -> str:
    root = Path(os.environ["USERPROFILE"]).joinpath(
        r".cache\huggingface\hub\models--BAAI--bge-small-zh-v1.5\snapshots"
    )
    for d in root.iterdir():
        if d.is_dir() and (d / "config.json").exists():
            return str(d)
    raise RuntimeError("local bge snapshot not found")


async def llm_func(prompt, system_prompt=None, history_messages=None, **kw):
    """占位 LLM（向量模式不使用；LightRAG 初始化需要绑定角色）。"""
    from openai import AsyncOpenAI

    c = AsyncOpenAI(base_url=LLM_BASE, api_key="sk-local", timeout=600)
    msgs = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [
        {"role": "user", "content": prompt}
    ]
    r = await c.chat.completions.create(
        model=LLM_MODEL, messages=msgs, temperature=0, max_tokens=1024
    )
    return r.choices[0].message.content or ""


_model = None


def embed_sync(texts):
    global _model
    from sentence_transformers import SentenceTransformer

    if _model is None:
        _model = SentenceTransformer(bge_snapshot(), device="cpu")
    return _model.encode(
        list(texts), normalize_embeddings=True, convert_to_numpy=True, batch_size=32
    )


async def embed_func(texts):
    return embed_sync(texts)


def sidecar_key(chunk_id: str, text: str) -> str:
    return hashlib.sha1((chunk_id + "\u241f" + text).encode("utf-8")).hexdigest()[:16]


# --------------------------------------------------------------- 语料与切块
def load_old() -> tuple[list[dict], list[dict]]:
    docs = [json.loads(l) for l in (KB / "corpus.jsonl").read_text("utf-8").splitlines() if l.strip()]
    chunks = [json.loads(l) for l in (KB / "chunks.jsonl").read_text("utf-8").splitlines() if l.strip()]
    return docs, chunks


def load_additions() -> list[dict]:
    p = HERE / "corpus-additions.jsonl"
    rows = []
    for line in p.read_text("utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            if r.get("parse_status") == "completed" and r.get("text"):
                rows.append(r)
    return rows


def chunk_addition(doc: dict) -> list[dict]:
    """与 build_corpus.py 同一套切块器：法规按「第X条」，问答按「问/答」自然段。

    唯一补充：问答页出现 >820 字的整块（原语料 qa 块最大 820 字）时，按
    `build_corpus.split_long(target=550, hard=750)` 的句号滑窗再切，避免单块
    超出 bge 512 token 截断（原 71 篇没有这种长问答页，故只是把新文档对齐到原分布）。
    """
    lines = doc["text"].split("\n")
    out: list[dict] = []
    if doc["doc_type"] == "regulation":
        parts = [t.strip() for t, _kind in reg_chunks(lines)]
    else:
        parts = []
        for g in qa_chunks(lines, doc["title"]):
            t = "\n".join(drop_chrome(g)).strip()
            parts.extend(split_long(t, target=550, hard=750) if len(t) > 820 else [t])
    seq = 0
    for t in parts:
        if not t:
            continue
        out.append(
            {
                "chunk_id": f"{doc['doc_id']}-c{seq + 1:03d}",
                "doc_id": doc["doc_id"],
                "title": doc["title"],
                "source_url": doc["url"],
                "doc_type": doc["doc_type"],
                "text": t,
                "seq": seq,
                "added": True,
            }
        )
        seq += 1
    return out


def corpus_of_addition(doc: dict) -> dict:
    return {
        "doc_id": doc["doc_id"],
        "doc_type": doc["doc_type"],
        "fetched_at": doc.get("added_at", ""),
        "site": _host(doc["url"]),
        "source_url": doc["url"],
        "text": doc["text"],
        "title": doc["title"],
        "added_by": doc.get("added_by", ""),
        "source": doc.get("source", ""),
        "text_sha256": doc.get("text_sha256", ""),
    }


def _host(url: str) -> str:
    import re

    return re.sub(r"^https?://([^/]+).*$", r"\1", url)


# --------------------------------------------------------------------- 灌库
async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--keep", action="store_true")
    args = ap.parse_args()

    from lightrag import LightRAG
    from lightrag.utils import EmbeddingFunc

    old_docs, old_chunks = load_old()
    adds = load_additions()
    new_chunks: list[dict] = []
    for d in adds:
        new_chunks.extend(chunk_addition(d))
    rows = old_chunks + new_chunks
    docs = {d["doc_id"]: d for d in old_docs}
    for d in adds:
        docs[d["doc_id"]] = corpus_of_addition(d)
    if args.limit:
        rows = rows[: args.limit]
        docs = {did: d for did, d in docs.items() if did in {r["doc_id"] for r in rows}}

    OUT.mkdir(parents=True, exist_ok=True)
    # 只允许清本目录下的 store
    store_abs = STORE.resolve()
    if store_abs.exists() and not args.keep:
        assert str(store_abs).startswith(str(HERE.resolve())), "拒绝清理非 _wp10_index 目录"
        shutil.rmtree(store_abs)
    STORE.mkdir(parents=True, exist_ok=True)

    print(f"[load] old_docs={len(old_docs)} old_chunks={len(old_chunks)} "
          f"add_docs={len(adds)} add_chunks={len(new_chunks)} total={len(rows)}", flush=True)

    rag = LightRAG(
        working_dir=str(STORE),
        llm_model_func=llm_func,
        llm_model_name=LLM_MODEL,
        llm_model_max_async=1,
        embedding_func=EmbeddingFunc(
            embedding_dim=EMB_DIM,
            max_token_size=EMB_MAX_TOKENS,
            func=embed_func,
            model_name="BAAI/bge-small-zh-v1.5",
        ),
        embedding_func_max_async=1,
        embedding_batch_num=16,
    )
    t0 = time.time()
    await rag.initialize_storages()
    print(f"[init] {time.time()-t0:.1f}s", flush=True)

    tok = rag.tokenizer
    t1 = time.time()
    chunk_recs, vdb_recs, sc = {}, {}, []
    for i, r in enumerate(rows):
        cid = r["chunk_id"]
        text = r["text"]
        meta = {
            "doc_id": r["doc_id"],
            "title": r.get("title") or "",
            "source_url": r.get("source_url") or "",
            "doc_type": r.get("doc_type") or "",
            "seq": r.get("seq", i),
        }
        chunk_recs[cid] = {
            "content": text,
            "tokens": len(tok.encode(text)) if tok else len(text),
            "chunk_order_index": int(meta["seq"]),
            "full_doc_id": meta["doc_id"],
            "file_path": meta["source_url"],
            **meta,
        }
        vdb_recs[cid] = dict(chunk_recs[cid])
        sc.append({"k": sidecar_key(cid, text), "chunk_id": cid, "text": text, **meta})

    t2 = time.time()
    await rag.text_chunks.upsert(chunk_recs)
    print(f"[text_chunks] {len(chunk_recs)} recs {time.time()-t2:.1f}s", flush=True)

    t3 = time.time()
    await rag.chunks_vdb.upsert(vdb_recs)
    await rag.chunks_vdb.index_done_callback()
    print(f"[chunks_vdb] embed+persist {len(vdb_recs)} recs {time.time()-t3:.1f}s", flush=True)

    used = {r["doc_id"] for r in rows}
    fd = {}
    for did in sorted(used):
        d = docs.get(did)
        if not d:
            continue
        fd[did] = {
            "content": d.get("text") or "",
            "file_path": d.get("source_url") or "",
            "doc_id": did,
            "title": d.get("title") or "",
            "source_url": d.get("source_url") or "",
        }
    if fd:
        await rag.full_docs.upsert(fd)
        print(f"[full_docs] {len(fd)} docs", flush=True)

    SIDECAR.write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in sc), encoding="utf-8"
    )
    print(f"[sidecar] {SIDECAR} n={len(sc)}", flush=True)

    # 合并语料/块（可复跑的中间产物，验证脚本不依赖它）
    with CORPUS_OUT.open("w", encoding="utf-8") as f:
        for did in sorted(docs):
            if did in used:
                f.write(json.dumps(docs[did], ensure_ascii=False) + "\n")
    with CHUNKS_OUT.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    stat = {
        "chunks": len(chunk_recs),
        "chunks_old": len(old_chunks),
        "chunks_added": len(new_chunks),
        "docs": len(fd),
        "docs_old": len(old_docs),
        "docs_added": len(adds),
        "chars": sum(len(r["text"]) for r in rows),
        "tokens": sum(c["tokens"] for c in chunk_recs.values()),
        "elapsed_s": round(time.time() - t1, 1),
        "embed_only_elapsed_s": round(time.time() - t3, 1),
        "workdir": str(STORE),
        "mode": "vector_only",
        "calls_llm": 0,
        "note": "图谱关闭：未做实体/关系抽取；口径同 _cache/s1kb/build_vdb.py",
        "chunks_added_by_doc": {
            d["doc_id"]: sum(1 for c in new_chunks if c["doc_id"] == d["doc_id"]) for d in adds
        },
    }
    (OUT / "_build_stats.json").write_text(
        json.dumps(stat, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in stat.items() if k != "chunks_added_by_doc"},
                     ensure_ascii=False, indent=2), flush=True)
    try:
        await rag.finalize_storages()
    except Exception as e:  # noqa: BLE001
        print("finalize warn:", e)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(asyncio.run(main()))
