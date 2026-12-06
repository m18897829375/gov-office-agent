# -*- coding: utf-8 -*-
"""S1 RAG 对照臂 B：LightRAG（开源图谱 RAG）适配层。

统一适配层契约
--------------
    search_policy(query) -> top3 [{"title", "url", "snippet", "score"}, ...]

- 后端：LightRAG 1.5.8（lightrag-hku），工作目录 `_cache/s1kb/lightrag/`。
- 检索：LightRAG 公开检索 API `aquery_data()`，`mode="hybrid"`、`top_k=3`、
  `chunk_top_k=3`，不做 LLM 生成（结构化 chunk 级召回）。
- 注意：LightRAG 的 hybrid/mix 需要 1 次 LLM 调用做关键词抽取（hl/ll_keywords），
  naive（纯向量）不需要。降级后实际走 naive，故稳态查询 0 次 LLM。
- embedding：本地 bge-small-zh-v1.5（512d，查询侧加 bge 官方检索指令）。
- 异常：返回空列表，错误写入 `LAST_ERROR`；耗时写入 `LAST_ELAPSED_MS`。
- 完整元信息：`search_policy_full(query)` -> {"results", "error", "elapsed_ms", ...}。

关于图谱（P0 已定降级）
----------------------
条款级实体抽取实测约 10.4s/块（2.1 次 LLM 调用），2241 块 ≈ 6.5 小时、
单篇平均 5.5 分钟，远超「单篇 >2 分钟」阈值，故正式库按规格降级为
**关闭图谱、仅向量检索**。此时 hybrid 无图谱可走，适配层自动探测空图谱并
回落到 `naive`（纯向量），`mode_effective` 会如实回报；一旦图谱被填充，
`S1KB_LR_MODE=hybrid` 即可走 hybrid，无需改代码。

环境变量
--------
    S1KB_LR_MODE=hybrid|mix|naive|local|global   默认 hybrid（空图谱时自动回落）
    S1KB_LR_MIN_COS=0.2                          向量相似度下限（LightRAG 语义）
    S1KB_LR_DEDUP_DOC=1                          同文档去重后取 top-3（默认关，无收益）
    S1KB_LR_STORE=<path>                         覆盖工作目录（测试用）
    S1KB_LR_ALLOW_LLM=0                          禁用关键词抽取 LLM（hybrid 将退化）
    S1KB_LR_RERANK=1                             开启 cross-encoder 重排（**默认关**）
    S1KB_LR_RERANK_MODEL=<path|name>             重排模型；默认本地
                                                 `_cache/rerank-e193/models/bge-reranker-base`
    S1KB_LR_RERANK_POOL=20                       重排前候选池大小（开启重排时生效）
    S1KB_LR_RERANK_BATCH=16                      重排打分批大小
    S1KB_LR_RERANK_MAXLEN=512                    重排 tokenizer 截断长度

重排（E193 新增，默认关闭以保持历史产物可复现）
------------------------------------------------
LightRAG 本身只做向量召回，没有原生 rerank 开关（`enable_rerank` 只在服务端
LLM 重排路径上，本臂降级纯向量后不经过）。本臂在**适配层**加重排：

    候选池（默认 20 块，向量序） --bge-reranker-base(query, 块原文)--> top-3

- 默认 `S1KB_LR_RERANK=0`：候选池 = 3、不加载重排模型，行为与 E1–E4 历史
  产物逐字节一致（契约只返回 top-3）。
- 开启后 `score` 字段改为重排分（sigmoid），原向量余弦另存 `vec_score`，
  并附 `rank_before`（重排前在向量序中的位次），便于逐条看 top-3 变化。
- **不得当成「已验证生产能力」**：只有 CPU 单机、53+106 条小样本、单一
  重排模型，见 `_wp3_e194/recall.md`。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

S3 = Path(__file__).resolve().parents[1]
KB = S3 / "_cache" / "s1kb"
STORE = Path(os.environ.get("S1KB_LR_STORE") or (KB / "lightrag"))
SIDECAR = STORE / "_chunk_meta.jsonl"

EMB_MODEL = "BAAI/bge-small-zh-v1.5"
EMB_DIM = 512
EMB_MAX_TOKENS = 512
# bge 官方检索指令：只加在 query 侧（入库侧不加），与臂 C 保持一致
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："

TOPK = 3
SNIPPET_CHARS = 240
REQUEST_MODE = os.environ.get("S1KB_LR_MODE", "hybrid")
MIN_COS = float(os.environ.get("S1KB_LR_MIN_COS", "0.2"))
CALL_TIMEOUT_S = float(os.environ.get("S1KB_LR_TIMEOUT", "60"))
# 可选：同文档去重后再取 top-3（默认关闭，保持契约严格：top_k=3 个块）。
# 开启后单篇长文（reg-001 占 1157 块）不会挤占 3 个名额，见报告 ablation。
DEDUP_DOC = os.environ.get("S1KB_LR_DEDUP_DOC") == "1"
CANDIDATES = 12 if DEDUP_DOC else TOPK

# --- 重排（E193）：默认关，开启后历史产物不可复现 ------------------------- #
RERANK = os.environ.get("S1KB_LR_RERANK") == "1"
RERANK_MODEL = os.environ.get("S1KB_LR_RERANK_MODEL") or str(
    S3 / "_cache" / "rerank-e193" / "models" / "bge-reranker-base"
)
RERANK_POOL = int(os.environ.get("S1KB_LR_RERANK_POOL", "20"))
RERANK_BATCH = int(os.environ.get("S1KB_LR_RERANK_BATCH", "16"))
RERANK_MAXLEN = int(os.environ.get("S1KB_LR_RERANK_MAXLEN", "512"))

LAST_ERROR = ""
LAST_ELAPSED_MS = 0.0
LAST_MODE_EFFECTIVE = ""

_SPLITTER = re.compile(r"[\s\u3000]+")


def snippet(text: str, limit: int = SNIPPET_CHARS) -> str:
    """折叠空白，截断到 limit 字符。"""
    flat = _SPLITTER.sub(" ", (text or "").strip())
    flat = re.sub(r"\s+", " ", flat).strip()
    return flat if len(flat) <= limit else flat[:limit].rstrip() + "…"


def _bge_snapshot() -> str:
    root = Path(os.environ["USERPROFILE"]).joinpath(
        r".cache\huggingface\hub\models--BAAI--bge-small-zh-v1.5\snapshots"
    )
    for d in root.iterdir():
        if d.is_dir() and (d / "config.json").exists():
            return str(d)
    # 退化：交给 sentence-transformers 按模型名解析（需要网络）
    return EMB_MODEL


# --------------------------------------------------------------------------- #
# 单例：常驻事件循环线程 + 已初始化的 LightRAG 实例
# --------------------------------------------------------------------------- #
class _Backend:
    def __init__(self):
        self.loop = None
        self.thread = None
        self.rag = None
        self.model = None
        self.reranker = None       # CrossEncoder（仅 RERANK=1 时加载）
        self.rerank_error = ""
        self.meta_by_chunk = {}     # chunk_id -> {doc_id,title,source_url,...}
        self.meta_by_text = {}      # 原文 -> meta（chunk_id 对不上时的兜底）
        self.mode_effective = ""
        self.graph_nodes = 0
        self.ready = False
        self.init_error = ""

    # -- 初始化 ---------------------------------------------------------- #
    def start(self):
        if self.thread is not None:
            return
        # 事件循环在调用线程创建，确保 run_coroutine_threadsafe 之前已存在
        self.loop = asyncio.new_event_loop()
        ready = threading.Event()

        def _run_loop():
            asyncio.set_event_loop(self.loop)
            ready.set()
            self.loop.run_forever()

        self.thread = threading.Thread(target=_run_loop, name="lr-loop", daemon=True)
        self.thread.start()
        ready.wait(10)
        fut = asyncio.run_coroutine_threadsafe(self._init(), self.loop)
        fut.result(timeout=240)

    async def _init(self):
        from lightrag import LightRAG
        from lightrag.utils import EmbeddingFunc

        if not STORE.exists():
            raise FileNotFoundError(
                f"LightRAG 工作目录缺失: {STORE}（先跑 _cache/s1kb/build_vdb.py）"
            )

        # sidecar：chunk 元数据（doc_id/title/source_url）
        if SIDECAR.exists():
            for line in SIDECAR.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                m = json.loads(line)
                rec = {
                    "doc_id": m.get("doc_id", ""),
                    "title": m.get("title", ""),
                    "source_url": m.get("source_url", ""),
                    "doc_type": m.get("doc_type", ""),
                }
                self.meta_by_chunk[m.get("chunk_id", "")] = rec
                self.meta_by_text[m.get("text", "")] = rec

        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(_bge_snapshot(), device="cpu")

        async def embed_func(texts):
            # 只服务 query 侧：加 bge 检索指令（库内向量在 build_vdb.py 中已生成）
            if isinstance(texts, str):
                texts = [texts]
            batch = [QUERY_INSTRUCTION + t for t in texts]
            return self.model.encode(
                batch, normalize_embeddings=True, convert_to_numpy=True, batch_size=8
            )

        async def _llm(prompt, system_prompt=None, history_messages=None, **kw):
            """仅用于 hybrid/mix 的关键词抽取（LightRAG 必需）；naive 不会调用。

            实测 hybrid 每次查询会多 1 次 LLM 调用（约 1–2s），见报告。
            环境变量 S1KB_LR_ALLOW_LLM=0 可硬性禁用，此时 hybrid 会退化为
            用原始 query 当关键词（LightRAG 的兜底路径）。
            """
            if os.environ.get("S1KB_LR_ALLOW_LLM", "1") != "1":
                raise RuntimeError("本臂已禁用 LLM（S1KB_LR_ALLOW_LLM=0）")
            from openai import AsyncOpenAI

            client = AsyncOpenAI(
                base_url=os.environ.get("S1KB_LR_LLM_BASE", "http://127.0.0.1:6017/v1"),
                api_key="sk-local",
                timeout=60,
            )
            msgs = ([{"role": "system", "content": system_prompt}] if system_prompt else []) + [
                {"role": "user", "content": prompt}
            ]
            r = await client.chat.completions.create(
                model=os.environ.get("S1KB_LR_LLM_MODEL", "moe-a3b"),
                messages=msgs,
                temperature=0,
                max_tokens=int(kw.get("max_tokens") or 768),
            )
            return r.choices[0].message.content or ""

        self.rag = LightRAG(
            working_dir=str(STORE),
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
        await self.rag.initialize_storages()

        # 图谱是否为空 -> 决定 hybrid 是否可用
        try:
            labels = await self.rag.chunk_entity_relation_graph.get_all_labels()
            self.graph_nodes = len(labels)
        except Exception:  # noqa: BLE001
            self.graph_nodes = 0
        self.mode_effective = REQUEST_MODE if self.graph_nodes > 0 else "naive"
        self.ready = True

    # -- 检索 ------------------------------------------------------------ #
    def search(self, query: str, pool: int | None = None,
               rerank: bool | None = None, keep: int = TOPK) -> list[dict]:
        fut = asyncio.run_coroutine_threadsafe(
            self._asearch(query, pool=pool, rerank=rerank, keep=keep), self.loop)
        return fut.result(timeout=CALL_TIMEOUT_S)

    def _load_reranker(self):
        """懒加载 cross-encoder。失败只记错误、不抛给检索契约。"""
        if self.reranker is not None or self.rerank_error:
            return self.reranker
        try:
            from sentence_transformers import CrossEncoder

            path = Path(RERANK_MODEL)
            target = str(path) if path.exists() else RERANK_MODEL
            self.reranker = CrossEncoder(
                target, device="cpu", max_length=RERANK_MAXLEN,
                local_files_only=True,
            )
        except Exception as exc:  # noqa: BLE001
            self.rerank_error = f"{type(exc).__name__}: {exc}"
            self.reranker = None
        return self.reranker

    def rerank_scores(self, query: str, texts: list[str]) -> list[float] | None:
        """cross-encoder 打分（sigmoid 后的 0–1）。模型不可用返回 None。"""
        import numpy as np

        ce = self._load_reranker()
        if ce is None or not texts:
            return None
        pairs = [(query, t) for t in texts]
        raw = ce.predict(pairs, batch_size=RERANK_BATCH,
                         show_progress_bar=False, convert_to_numpy=True)
        arr = np.asarray(raw, dtype="float64").reshape(-1, len(texts))[0]
        # bge-reranker 输出 logits：单类 sigmoid；已是概率则原样返回
        if arr.min() < 0.0 or arr.max() > 1.0:
            arr = 1.0 / (1.0 + np.exp(-arr))
        return [float(x) for x in arr]

    async def _asearch(self, query: str, pool: int | None = None,
                       rerank: bool | None = None, keep: int = TOPK) -> list[dict]:
        import numpy as np
        from lightrag import QueryParam

        do_rerank = RERANK if rerank is None else bool(rerank)
        n_pool = int(pool or (RERANK_POOL if do_rerank else CANDIDATES))
        n_pool = max(n_pool, TOPK)

        res = await self.rag.aquery_data(
            query,
            param=QueryParam(
                mode=self.mode_effective,
                top_k=TOPK,
                chunk_top_k=n_pool,
                enable_rerank=False,
            ),
        )
        data = (res or {}).get("data") or {}
        chunks = data.get("chunks") or []
        if not chunks:
            return []

        qv = self.model.encode(
            [QUERY_INSTRUCTION + query], normalize_embeddings=True, convert_to_numpy=True
        )[0]
        metas, contents = [], []
        for c in chunks[:n_pool]:
            content = c.get("content") or ""
            cid = c.get("chunk_id") or ""
            meta = self.meta_by_chunk.get(cid) or self.meta_by_text.get(content) or {}
            if not meta:
                # 最后兜底：用 LightRAG 记录的 file_path
                fp = c.get("file_path") or ""
                meta = {"doc_id": "", "title": fp, "source_url": fp, "doc_type": ""}
            metas.append((cid, meta))
            contents.append(content)
        # 批量编码候选项，避免逐条 encode 的调用开销
        cvs = self.model.encode(
            contents, normalize_embeddings=True, convert_to_numpy=True, batch_size=8
        ) if contents else []
        cand = []
        for pos, ((cid, meta), content, cv) in enumerate(zip(metas, contents, cvs), 1):
            cand.append({
                "title": meta.get("title", ""),
                "url": meta.get("source_url", ""),
                "snippet": snippet(content),
                "score": round(float(np.dot(qv, cv)), 6),
                "chunk_id": cid,
                "doc_id": meta.get("doc_id", ""),
                "rank_vec": pos,          # 重排前（向量序）位次
            })
        cand.sort(key=lambda r: r["score"], reverse=True)
        for pos, r in enumerate(cand, 1):
            r["rank_vec"] = pos

        if do_rerank and cand:
            rs = self.rerank_scores(query, [
                self.meta_text(r) for r in cand
            ])
            if rs is not None and len(rs) == len(cand):
                for r, s in zip(cand, rs):
                    r["vec_score"] = r["score"]
                    r["score"] = round(s, 6)
                cand.sort(key=lambda r: r["score"], reverse=True)
                for pos, r in enumerate(cand, 1):
                    r["rank_rerank"] = pos

        if DEDUP_DOC:
            seen, kept = set(), []
            for r in cand:
                if r["doc_id"] in seen:
                    continue
                seen.add(r["doc_id"])
                kept.append(r)
                if len(kept) >= TOPK:
                    break
            cand = kept
        return cand[:TOPK] if keep > 0 else cand

    @staticmethod
    def meta_text(cand: dict) -> str:
        """重排输入：标题 + 块原文（snippet 已折叠空白，直接用它保证同源）。"""
        return f"{cand.get('title', '')}\n{cand.get('snippet', '')}"


_B = _Backend()
_START_LOCK = threading.Lock()


def _backend() -> _Backend:
    global LAST_ERROR
    if not _B.ready:
        with _START_LOCK:
            if not _B.ready:
                _B.start()
    return _B


# --------------------------------------------------------------------------- #
# 对外契约
# --------------------------------------------------------------------------- #
def search_policy(query: str) -> list[dict]:
    """检索 top-3。异常时返回 []，错误信息见 LAST_ERROR。"""
    global LAST_ERROR, LAST_ELAPSED_MS, LAST_MODE_EFFECTIVE
    t0 = time.perf_counter()
    try:
        b = _backend()
        results = b.search(query)
        LAST_ERROR = ""
        LAST_MODE_EFFECTIVE = b.mode_effective
    except Exception as exc:  # noqa: BLE001 - 契约要求吞掉异常只回报
        results = []
        LAST_ERROR = f"{type(exc).__name__}: {exc}"
    LAST_ELAPSED_MS = round((time.perf_counter() - t0) * 1000, 2)
    return results


def search_policy_full(query: str) -> dict:
    """与 search_policy 同逻辑，额外回报 error / elapsed_ms / 生效模式。"""
    results = search_policy(query)
    return {
        "results": results,
        "error": LAST_ERROR,
        "elapsed_ms": LAST_ELAPSED_MS,
        "mode_requested": REQUEST_MODE,
        "mode_effective": LAST_MODE_EFFECTIVE,
        "rerank": RERANK,
    }


def search_candidates(query: str, pool: int = RERANK_POOL,
                      rerank: bool | None = None) -> dict:
    """E193 评测用：返回候选池的**完整**排序（默认不截断到 top-3）。

    - `rerank=False` -> 纯向量序（等价历史基线，仅候选池放宽到 pool 个块）
    - `rerank=True`  -> 向量召回 pool 个块后用 cross-encoder 重排
    每条候选带 `rank_vec`（向量序位次）、`rank_rerank`（重排位次，仅重排时）、
    `vec_score`（重排时保留原余弦）。异常时 results=[]，错误见 LAST_ERROR。
    """
    global LAST_ERROR, LAST_ELAPSED_MS, LAST_MODE_EFFECTIVE
    t0 = time.perf_counter()
    try:
        b = _backend()
        results = b.search(query, pool=pool, rerank=rerank, keep=0)
        LAST_ERROR = ""
        LAST_MODE_EFFECTIVE = b.mode_effective
        rerank_err = b.rerank_error
    except Exception as exc:  # noqa: BLE001
        results = []
        LAST_ERROR = f"{type(exc).__name__}: {exc}"
        rerank_err = ""
    LAST_ELAPSED_MS = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "results": results,
        "error": LAST_ERROR,
        "rerank_error": rerank_err,
        "elapsed_ms": LAST_ELAPSED_MS,
        "mode_effective": LAST_MODE_EFFECTIVE,
        "rerank": bool(RERANK if rerank is None else rerank),
        "pool": pool,
    }


def health() -> dict:
    """体检：工作目录与索引是否就绪（不抛异常）。"""
    info = {
        "store": str(STORE),
        "store_ok": STORE.exists(),
        "sidecar": str(SIDECAR),
        "sidecar_ok": SIDECAR.exists(),
        "mode_requested": REQUEST_MODE,
        "mode_effective": "",
        "graph_nodes": 0,
        "chunks": 0,
        "lightrag_version": "",
        "error": "",
    }
    try:
        import lightrag as _lr

        info["lightrag_version"] = getattr(_lr, "__version__", "")
    except Exception:  # noqa: BLE001
        pass
    try:
        b = _backend()
        info.update(
            mode_effective=b.mode_effective,
            graph_nodes=b.graph_nodes,
            chunks=len(b.meta_by_chunk),
        )
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(health(), ensure_ascii=False, indent=1))
    for q in sys.argv[1:] or ["老小区更换电梯能用维修基金吗？"]:
        r = search_policy_full(q)
        print(f"\nQ: {q}  ({r['elapsed_ms']}ms, mode={r['mode_effective']}, error={r['error'] or '-'})")
        for i, h in enumerate(r["results"], 1):
            print(f"  {i}. [{h['score']:.4f}] {h['title']}\n     {h['url']}\n     {h['snippet'][:110]}...")
