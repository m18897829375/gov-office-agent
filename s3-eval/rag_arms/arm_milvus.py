# -*- coding: utf-8 -*-
"""S1 RAG 对照基线臂 C：自研混合检索（BM25 + Milvus 向量，RRF k=60）。

统一适配层契约
--------------
    search_policy(query) -> top3 [{"title", "url", "snippet", "score"}, ...]

- 内部：jieba 分词的 BM25（rank_bm25）top-20 与 bge-small-zh-v1.5 向量 top-20
  做 RRF（k=60）融合，标题命中 query 关键词的块权重 ×1.2，取 top-3。
- 异常：返回空列表，错误写入 `LAST_ERROR`；每次调用耗时写入 `LAST_ELAPSED_MS`。
- 需要完整元信息时用 `search_policy_full(query)` ->
  {"results": [...], "error": str, "elapsed_ms": float}。

依赖产物（由 _cache/s1kb/build_milvus_arm.py 生成）
--------------------------------------------------
    _cache/s1kb/milvus/bm25_chunks.pkl     BM25 模型 + chunk 元数据
    Milvus collection s1kb_chunks_bge_small_zh_v1_5   (512d, COSINE)

环境变量
--------
    S1KB_MILVUS_URI     默认 http://127.0.0.1:19530
    S1KB_BM25_ONLY=1    仅 BM25（向量库不可用时降级，默认关闭）
    S1KB_EMB_MODEL      覆盖 embedding 模型名/路径（默认 BAAI/bge-small-zh-v1.5）

HF 离线（E194 修复，此前是 bug）
--------------------------------
历史问题：`HF_HUB_OFFLINE` 的 `setdefault` 写在
`from sentence_transformers import ...` **之后**，而 `huggingface_hub` 在 import
时就把该常量读进 `huggingface_hub.constants.HF_HUB_OFFLINE`（HTTP 层在
`utils/_http.py` 里读的正是这个模块常量）。于是那句 setdefault 只改了
`os.environ`、改不动常量：外部不预设环境变量时，臂会去 huggingface.co 做
文件探测（10s 超时 × 5 次重试），一条 query 都跑不出来。

现修复为三层，**不设任何外部环境变量也能离线加载**：
1. `os.environ.setdefault` 放在本模块所有重依赖 import **之前**（第 34–40 行）；
2. `_force_hf_offline()`：若环境仍处于离线（默认），把已 import 的
   `huggingface_hub.constants.HF_HUB_OFFLINE` 与
   `transformers.utils.hub._is_offline_mode` 一并钉住——覆盖「同进程里别的
   模块先 import 了 hub」这一调用方预设 env 才能绕过的场景；
3. `_bge_snapshot()` 解析本地 HF 缓存快照目录并直接把**路径**交给
   SentenceTransformer（`local_files_only=True`），正常路径完全不碰 hub。
证据：`_wp3_e194/milvus_offline_test.txt`（`python _wp3_e194/test_milvus_offline.py`）。
"""
from __future__ import annotations

import os

# --- HF 离线开关必须在任何 huggingface_hub / sentence_transformers import 之前 ---
# （E194 修复：原来写在 _load_model() 里 import 之后，对 hub 常量无效）
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

import pickle
import re
import threading
import time
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
KB = S3 / "_cache" / "s1kb"
ART = KB / "milvus"
BM25_PKL = ART / "bm25_chunks.pkl"

MILVUS_URI = os.environ.get("S1KB_MILVUS_URI", "http://127.0.0.1:19530")
COLLECTION = "s1kb_chunks_bge_small_zh_v1_5"
EMB_MODEL = os.environ.get("S1KB_EMB_MODEL") or "BAAI/bge-small-zh-v1.5"
QUERY_INSTRUCTION = "为这个句子生成表示以用于检索相关文章："

TOP_K_EACH = 20      # 两路各取 top-20
RRF_K = 60           # RRF 融合常数
TITLE_BOOST = 1.2    # 标题命中加权
TOPK = 3             # 最终返回条数
SNIPPET_CHARS = 240
# 可选：同文档去重后再取 top-3（默认关闭，保持基线严格符合规格；
# 开启后 53 条 grade2 top3 命中率 94.3% -> 98.1%，见报告）
DEDUP_DOC = os.environ.get("S1KB_DEDUP_DOC") == "1"

_PUNCT = re.compile(r"[\s\u3000，。、；：？！“”‘’（）()《》〈〉【】\[\],.;:!?\"'\-—…·|/\\]+")
_SPLITTER = re.compile(r"[\s\u3000]+")

LAST_ERROR = ""
LAST_ELAPSED_MS = 0.0

_LOCK = threading.Lock()
_STATE: dict | None = None
# 熔断：Milvus 不可达时 pymilvus 内部重试约 15s/次；记住失败，短期内快速失败
_LOAD_FAIL: tuple[float, str] | None = None
_LOAD_FAIL_TTL = 60.0
CONNECT_TIMEOUT_S = 5


# --------------------------------------------------------------------------- #
# 分词 / 文本工具
# --------------------------------------------------------------------------- #
def tokenize(text: str) -> list[str]:
    """jieba 搜索引擎模式分词；丢掉纯标点与空白。"""
    import jieba

    out = []
    for tok in jieba.cut_for_search(text or ""):
        tok = tok.strip().lower()
        if not tok or _PUNCT.fullmatch(tok):
            continue
        out.append(tok)
    return out


def snippet(text: str, limit: int = SNIPPET_CHARS) -> str:
    """折叠空白，截断到 limit 字符。"""
    flat = _SPLITTER.sub(" ", (text or "").strip())
    flat = re.sub(r"\s+", " ", flat).strip()
    return flat if len(flat) <= limit else flat[:limit].rstrip() + "…"


def count_lines(p: Path) -> int:
    """数 JSONL 行数（用于体检/新鲜度判断）。"""
    with p.open("r", encoding="utf-8", errors="ignore") as fh:
        return sum(1 for line in fh if line.strip())


# --------------------------------------------------------------------------- #
# 资源加载
# --------------------------------------------------------------------------- #
def _load() -> dict:
    """惰性加载 BM25 产物 + embedding 模型 + Milvus 客户端（进程内单次）。"""
    global _STATE, _LOAD_FAIL
    if _STATE is not None:
        return _STATE
    if _LOAD_FAIL and time.time() - _LOAD_FAIL[0] < _LOAD_FAIL_TTL:
        raise RuntimeError(f"上次加载失败，熔断中({_LOAD_FAIL_TTL:.0f}s): {_LOAD_FAIL[1]}")
    with _LOCK:
        if _STATE is not None:
            return _STATE
        try:
            state = _load_state()
        except Exception as exc:  # noqa: BLE001 - 记下失败原因供熔断
            _LOAD_FAIL = (time.time(), f"{type(exc).__name__}: {exc}")
            raise
        _STATE = state
        _LOAD_FAIL = None
        return _STATE


def _load_state() -> dict:
    if not BM25_PKL.exists():
        raise FileNotFoundError(
            f"BM25 产物缺失: {BM25_PKL}（先跑 _cache/s1kb/build_milvus_arm.py）"
        )
    with BM25_PKL.open("rb") as fh:
        blob = pickle.load(fh)

    meta = blob["meta"]                       # [{chunk_id, doc_id, title, ...}]
    state = {
        "bm25": blob["bm25"],
        "meta": meta,
        "ids": blob["chunk_ids"],
        "index": {m["chunk_id"]: i for i, m in enumerate(meta)},
        "title_tokens": blob["title_tokens"],  # 与 meta 同序
        "params": blob.get("params", {}),
        "model": None,
        "client": None,
    }
    if os.environ.get("S1KB_BM25_ONLY") != "1":
        state["model"] = _load_model()
        state["client"] = _load_client()
    return state


def _force_hf_offline() -> None:
    """把「已 import 的」hub/transformers 离线常量钉住（E194）。

    只改常量、不覆盖调用方显式设的 HF_HUB_OFFLINE=0（那时调用方自己要联网）。
    覆盖的场景：同进程里 lightrag / 其它臂先把 huggingface_hub import 进来，
    常量已在 import 时定型（False），此时仅改 os.environ 无效。
    """
    if os.environ.get("HF_HUB_OFFLINE", "1") != "1":
        return
    try:  # huggingface_hub 的 HTTP 层读的就是这个模块常量
        import huggingface_hub.constants as hc

        hc.HF_HUB_OFFLINE = True
    except Exception:  # noqa: BLE001 - hub 不存在时无需处理
        pass
    try:  # transformers 侧另有自己的缓存副本
        import transformers.utils.hub as th

        th._is_offline_mode = True
    except Exception:  # noqa: BLE001
        pass


def _bge_snapshot() -> str | None:
    """本地 HF 缓存里的 bge 快照目录；找不到返回 None（交给模型名解析）。"""
    hub = Path(os.environ.get("HF_HOME") or
               Path(os.environ.get("USERPROFILE") or Path.home())
               .joinpath(".cache", "huggingface", "hub"))
    slug = "models--" + EMB_MODEL.replace("/", "--")
    root = hub / slug / "snapshots"
    if not root.is_dir():
        return None
    # 多个快照时取 config.json 最新的一个
    cands = [d for d in root.iterdir() if (d / "config.json").exists()]
    if not cands:
        return None
    return str(max(cands, key=lambda d: (d / "config.json").stat().st_mtime))


def _load_model():
    """加载 embedding 模型：优先本地快照路径，全程不访问网络。"""
    _force_hf_offline()
    from sentence_transformers import SentenceTransformer

    target = _bge_snapshot() or EMB_MODEL
    try:
        return SentenceTransformer(target, device="cpu", local_files_only=True)
    except TypeError:  # 老版本 ST 不认 local_files_only
        return SentenceTransformer(target, device="cpu")


def _load_client():
    from pymilvus import MilvusClient

    client = MilvusClient(uri=MILVUS_URI, timeout=CONNECT_TIMEOUT_S)
    if not client.has_collection(COLLECTION):
        raise RuntimeError(f"Milvus collection 不存在: {COLLECTION} @ {MILVUS_URI}")
    try:
        client.load_collection(COLLECTION)
    except Exception:  # noqa: BLE001 - 已加载时重复 load 会报错，忽略
        pass
    return client


# --------------------------------------------------------------------------- #
# 两路召回 + RRF 融合
# --------------------------------------------------------------------------- #
def _bm25_top(qtokens: list[str], k: int) -> list[tuple[int, float]]:
    """BM25 top-k -> [(chunk_index, score)]，按分降序，score<=0 丢弃。"""
    st = _STATE
    if not qtokens:
        return []
    scores = st["bm25"].get_scores(qtokens)
    ranked = sorted(range(len(scores)), key=lambda i: scores[i], reverse=True)
    out = []
    for i in ranked[: k * 4]:
        s = float(scores[i])
        if s <= 0.0:
            break
        out.append((i, s))
        if len(out) >= k:
            break
    return out


def _vector_top(query: str, k: int) -> list[str]:
    """向量 top-k -> [chunk_id]（COSINE 相似度降序）。"""
    st = _STATE
    vec = st["model"].encode(
        [QUERY_INSTRUCTION + query], normalize_embeddings=True, convert_to_numpy=True
    )[0].tolist()
    hits = st["client"].search(
        COLLECTION, data=[vec], limit=k, output_fields=["doc_id"]
    )
    out = []
    for h in hits[0] if hits else []:
        cid = h.get("chunk_id") or h.get("id")
        if cid is not None:
            out.append(str(cid))
    return out


def fuse(qtokens: list[str], bm25_top: list[tuple[int, float]],
         vec_ids: list[str]) -> list[tuple[int, float]]:
    """RRF(k=60) 融合两路排名，再对标题命中 query 关键词的块 ×1.2。

    返回 [(chunk_index, fused_score)]，按分降序。
    """
    st = _STATE
    fused: dict[int, float] = {}
    for rank, (idx, _s) in enumerate(bm25_top, 1):
        fused[idx] = fused.get(idx, 0.0) + 1.0 / (RRF_K + rank)
    rank = 0
    for cid in vec_ids:
        idx = st["index"].get(cid)
        if idx is None:
            continue
        rank += 1
        fused[idx] = fused.get(idx, 0.0) + 1.0 / (RRF_K + rank)

    qset = set(qtokens)
    for idx in list(fused):
        if qset & st["title_tokens"][idx]:
            fused[idx] *= TITLE_BOOST
    return sorted(fused.items(), key=lambda kv: kv[1], reverse=True)


def _search(query: str) -> list[dict]:
    st = _load()
    qtokens = tokenize(query)
    bm = _bm25_top(qtokens, TOP_K_EACH)
    vec = [] if st["client"] is None else _vector_top(query, TOP_K_EACH)
    ranked = fuse(qtokens, bm, vec)

    if DEDUP_DOC:
        seen, kept = set(), []
        for idx, score in ranked:
            doc_id = st["meta"][idx]["doc_id"]
            if doc_id in seen:
                continue
            seen.add(doc_id)
            kept.append((idx, score))
            if len(kept) >= TOPK:
                break
        ranked = kept
    else:
        ranked = ranked[:TOPK]

    out = []
    for idx, score in ranked:
        m = st["meta"][idx]
        out.append({
            "title": m["title"],
            "url": m["source_url"],
            "snippet": snippet(m["text"]),
            "score": round(float(score), 6),
        })
    return out


# --------------------------------------------------------------------------- #
# 对外契约
# --------------------------------------------------------------------------- #
def search_policy(query: str) -> list[dict]:
    """检索 top-3。异常时返回 []，错误信息见 LAST_ERROR。"""
    global LAST_ERROR, LAST_ELAPSED_MS
    t0 = time.perf_counter()
    try:
        results = _search(query)
        LAST_ERROR = ""
    except Exception as exc:  # noqa: BLE001 - 契约要求吞掉异常只回报
        results = []
        LAST_ERROR = f"{type(exc).__name__}: {exc}"
    LAST_ELAPSED_MS = round((time.perf_counter() - t0) * 1000, 2)
    return results


def search_policy_full(query: str) -> dict:
    """与 search_policy 同逻辑，额外回报 error / elapsed_ms。"""
    results = search_policy(query)
    return {"results": results, "error": LAST_ERROR, "elapsed_ms": LAST_ELAPSED_MS}


def health() -> dict:
    """体检：产物与 Milvus 是否就绪（不抛异常）。"""
    info = {"bm25_pkl": str(BM25_PKL), "bm25_ok": BM25_PKL.exists(),
            "milvus_uri": MILVUS_URI, "collection": COLLECTION, "milvus_ok": False,
            "chunks": 0, "stale": False, "stale_detail": "", "error": "",
            "hf_offline_env": os.environ.get("HF_HUB_OFFLINE"),
            "emb_model": EMB_MODEL, "emb_snapshot": _bge_snapshot()}
    try:
        import huggingface_hub.constants as hc

        info["hf_offline_constant"] = bool(hc.HF_HUB_OFFLINE)
    except Exception:  # noqa: BLE001
        info["hf_offline_constant"] = None
    chunks_jsonl = KB / "chunks.jsonl"
    if BM25_PKL.exists() and chunks_jsonl.exists():
        idx_mt = BM25_PKL.stat().st_mtime
        cur_mt = chunks_jsonl.stat().st_mtime
        if cur_mt > idx_mt + 1:
            info["stale"] = True
            info["stale_detail"] = (
                f"chunks.jsonl 比索引新 {cur_mt - idx_mt:.0f}s（chunks={count_lines(chunks_jsonl)}），"
                f"需重跑 build_milvus_arm.py"
            )
    try:
        st = _load()
        info["chunks"] = len(st["meta"])
        info["milvus_ok"] = st["client"] is not None
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


if __name__ == "__main__":
    import json
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(health(), ensure_ascii=False, indent=1))
    for q in sys.argv[1:] or ["老小区更换电梯能用维修基金吗？"]:
        r = search_policy_full(q)
        print(f"\nQ: {q}  ({r['elapsed_ms']}ms, error={r['error'] or '-'})")
        for i, h in enumerate(r["results"], 1):
            print(f"  {i}. [{h['score']:.6f}] {h['title']}\n     {h['url']}\n     {h['snippet'][:100]}...")
