# -*- coding: utf-8 -*-
"""S1 RAG 对照臂 A：本机 WeKnora（独立知识库 s1-bench）作为检索后端。

统一适配层契约
--------------
    search_policy(query) -> top3 [{"title", "url", "snippet", "score"}, ...]

- 检索走 WeKnora 的 `POST /api/v1/knowledge-bases/{kb}/hybrid-search`
  （向量 + 关键词混合召回，单库 = s1-bench）。
- 异常：返回空列表，错误写入 `LAST_ERROR`；耗时写入 `LAST_ELAPSED_MS`；
  每次调用另追加一行到 `_cache/s1kb/arm_weknora_calls.jsonl`。
- 需要完整元信息时用 `search_policy_full(query)` ->
  {"results": [...], "error": str, "elapsed_ms": float}。

固定检索参数（本臂所有评测共用的常量，写死在此处，不随 query 变化）
------------------------------------------------------------------
    RECALL_TOP_N   = 30    hybrid-search 的 match_count（WeKnora 实际返回 ~50-60 条候选）
    RERANK_TOP_N   = 20    进入重排的候选数（按 WeKnora 融合分取前 N）
    TOPK           = 3     最终返回条数
    HYBRID         = 开    disable_vector_match=false + disable_keywords_match=false
    VEC_THRESHOLD  = 0.0   召回阈值置 0：宽召回，交给重排收敛
    KEY_THRESHOLD  = 0.0   同上
    RERANK         = 开    WeKnora 检索路由没有 rerank 开关（重排只在它的 chat 管道
                           /chat_pipeline/rerank.go 里生效，见报告“取舍”一节），
                           因此本臂在 WeKnora 召回之后加一级本地重排：
                           score = 0.6*cos(query, chunk) + 0.4*字面二元覆盖
                           （nomic-embed-text 走本机 Ollama，与库内向量同一模型）

环境变量
--------
    S1KB_WK_BASE     默认 http://127.0.0.1:8090/api/v1
    S1KB_WK_KB_ID    默认 s1-bench 的知识库 id
    S1KB_WK_API_KEY  默认读 _cache/s1kb/.weknora_key
    S1KB_WK_TIMEOUT  单次 HTTP 超时秒数，默认 20
    S1KB_RERANK=0    关闭本地重排（降级为纯 WeKnora 融合分排序）
    S1KB_DEDUP_DOC=1 同一文档只保留最高分块后再取 top-3（与臂 C 同名开关同义）
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
CACHE = S3 / "_cache" / "s1kb"
CALL_LOG = CACHE / "arm_weknora_calls.jsonl"

BASE = os.environ.get("S1KB_WK_BASE", "http://127.0.0.1:8090/api/v1")
KB_ID = os.environ.get("S1KB_WK_KB_ID", "3b3ca444-7f1f-4a13-aafe-59279678ffed")
TENANT_ID = os.environ.get("S1KB_WK_TENANT", "10000")
OLLAMA = os.environ.get("S1KB_OLLAMA", "http://127.0.0.1:11434")
EMB_MODEL = "nomic-embed-text:latest"

RECALL_TOP_N = 30
RERANK_TOP_N = 20
TOPK = 3
VEC_THRESHOLD = 0.0
KEY_THRESHOLD = 0.0
SNIPPET_CHARS = 240
RERANK_WEIGHT_COS = 0.6
RERANK_WEIGHT_LEX = 0.4
TIMEOUT_S = float(os.environ.get("S1KB_WK_TIMEOUT", "20"))
RERANK = os.environ.get("S1KB_RERANK") != "0"
RERANK_MODE = os.environ.get("S1KB_RERANK_MODE", "lex")  # lex | embed
DEDUP_DOC = os.environ.get("S1KB_DEDUP_DOC") == "1"

LAST_ERROR = ""
LAST_ELAPSED_MS = 0.0

_LOCK = threading.Lock()
_LOG_LOCK = threading.Lock()
_WS = re.compile(r"\s+")
_HEADING = re.compile(r"^\s*#\s+.*?\n")


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def _api_key() -> str:
    key = os.environ.get("S1KB_WK_API_KEY", "").strip()
    if key:
        return key
    path = CACHE / ".weknora_key"
    if path.exists():
        return path.read_text(encoding="utf-8").strip()
    raise RuntimeError(f"缺少 WeKnora API key：设置 S1KB_WK_API_KEY 或写入 {path}")


def _post(url: str, body: dict, headers: dict, timeout: float) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"HTTP {exc.code}: {detail}") from None
    except urllib.error.URLError as exc:
        raise RuntimeError(f"transport: {exc.reason}") from None
    return json.loads(payload) if payload else {}


def _get(url: str, headers: dict, timeout: float) -> dict:
    req = urllib.request.Request(url, headers=headers, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = resp.read().decode("utf-8", "replace")
    return json.loads(payload) if payload else {}


def _wk_headers() -> dict:
    return {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "X-API-Key": _api_key(),
        "X-Tenant-ID": TENANT_ID,
    }


def snippet(text: str, limit: int = SNIPPET_CHARS) -> str:
    """去掉知识块开头的 markdown 标题行，折叠空白并截断。"""
    flat = _HEADING.sub("", text or "")
    flat = _WS.sub(" ", flat).strip()
    return flat if len(flat) <= limit else flat[:limit].rstrip() + "…"


def _bigrams(text: str) -> set[str]:
    clean = _WS.sub("", text or "").lower()
    return {clean[i:i + 2] for i in range(len(clean) - 1)}


def _lex_overlap(qgrams: set[str], text: str) -> float:
    """query 二元组被文本覆盖的比例（0-1），对中文条款措辞命中敏感。"""
    if not qgrams:
        return 0.0
    hits = sum(1 for g in qgrams if g in text)
    return hits / len(qgrams)


def _parse_meta(raw: str) -> dict:
    """WeKnora 把 custom_metadata 摊平成 `key: value` 行。"""
    out = {}
    for line in (raw or "").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


# --------------------------------------------------------------------------- #
# 召回（WeKnora hybrid-search）
# --------------------------------------------------------------------------- #
def _recall(query: str) -> list[dict]:
    body = {
        "query_text": query,
        "match_count": RECALL_TOP_N,
        "vector_threshold": VEC_THRESHOLD,
        "keyword_threshold": KEY_THRESHOLD,
        "disable_vector_match": False,
        "disable_keywords_match": False,
    }
    env = _post(f"{BASE}/knowledge-bases/{KB_ID}/hybrid-search", body, _wk_headers(), TIMEOUT_S)
    return env.get("data") or []


# --------------------------------------------------------------------------- #
# 本地重排（nomic-embed-text 余弦 + 字面二元覆盖）
# --------------------------------------------------------------------------- #
def _embed(inputs: list[str], timeout: float = 30.0) -> list[list[float]]:
    body = {"model": EMB_MODEL, "input": inputs}
    headers = {"Content-Type": "application/json"}
    env = _post(f"{OLLAMA}/api/embed", body, headers, timeout)
    return env.get("embeddings") or []


def _cos(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return 0.0 if na == 0.0 or nb == 0.0 else dot / (na * nb)


def _rerank(query: str, hits: list[dict], qgrams: set[str]) -> list[dict]:
    """对 WeKnora 候选块重打分，返回按新分降序的列表。

    两种模式（S1KB_RERANK_MODE）：
      * "lex"（默认）：0.5*归一化 WeKnora 融合分 + 0.5*query 二元组字面覆盖。
        纯本地计算（<10ms），不受 Ollama/GPU 争用影响。
      * "embed"：0.6*cos(query, chunk) + 0.4*字面覆盖，走本机 Ollama
        nomic-embed-text（与库内向量同模型）。语义更细，但每次要多一次
        21 条批量 embedding：空载 ~200ms，与其它臂抢 GPU 时可到 3s。
    重排自身失败时原样返回（降级不报错）。
    """
    lex = {id(h): _lex_overlap(qgrams, snippet(h.get("content") or "", 400)) for h in hits}
    if RERANK_MODE != "embed":
        raw = [float(h.get("score") or 0.0) for h in hits]
        hi = max(raw) if raw else 1.0
        lo = min(raw) if raw else 0.0
        span = (hi - lo) or 1.0
        scored = []
        for h in hits:
            wk_norm = (float(h.get("score") or 0.0) - lo) / span
            item = dict(h)
            item["_rerank_score"] = 0.5 * wk_norm + 0.5 * lex[id(h)]
            scored.append(item)
        scored.sort(key=lambda h: h["_rerank_score"], reverse=True)
        return scored

    texts = [snippet(h.get("content") or "", 400) for h in hits]
    try:
        vectors = _embed([query] + texts)
    except Exception:  # noqa: BLE001 - 重排是增强项，不可用时退回融合分
        return hits
    if len(vectors) != len(hits) + 1:
        return hits
    qv = vectors[0]
    scored = []
    for h, vec in zip(hits, vectors[1:]):
        combined = RERANK_WEIGHT_COS * _cos(qv, vec) + RERANK_WEIGHT_LEX * lex[id(h)]
        item = dict(h)
        item["_rerank_score"] = combined
        scored.append(item)
    scored.sort(key=lambda h: h["_rerank_score"], reverse=True)
    return scored


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def _search(query: str) -> list[dict]:
    hits = _recall(query)
    if not hits:
        return []
    hits = sorted(hits, key=lambda h: float(h.get("score") or 0), reverse=True)[:RERANK_TOP_N]
    if RERANK:
        hits = _rerank(query, hits, _bigrams(query))
    else:
        hits = [dict(h, _rerank_score=float(h.get("score") or 0)) for h in hits]

    if DEDUP_DOC:
        seen, kept = set(), []
        for h in hits:
            meta = _parse_meta(h.get("knowledge_custom_metadata") or "")
            doc_id = meta.get("doc_id") or h.get("knowledge_id")
            if doc_id in seen:
                continue
            seen.add(doc_id)
            kept.append(h)
            if len(kept) >= TOPK:
                break
        hits = kept
    else:
        hits = hits[:TOPK]

    out = []
    for h in hits:
        meta = _parse_meta(h.get("knowledge_custom_metadata") or "")
        out.append({
            "title": h.get("knowledge_title") or meta.get("doc_id") or "",
            "url": meta.get("source_url", ""),
            "snippet": snippet(h.get("content") or ""),
            "score": round(float(h.get("_rerank_score") or 0.0), 6),
        })
    return out


def _log(query: str, payload: dict) -> None:
    try:
        CACHE.mkdir(parents=True, exist_ok=True)
        with _LOG_LOCK, CALL_LOG.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except OSError:
        pass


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
    _log(query, {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "query": query,
        "n": len(results),
        "elapsed_ms": LAST_ELAPSED_MS,
        "error": LAST_ERROR,
        "top": [{"title": r["title"], "score": r["score"]} for r in results],
    })
    return results


def search_policy_full(query: str) -> dict:
    """与 search_policy 同逻辑，额外回报 error / elapsed_ms。"""
    results = search_policy(query)
    return {"results": results, "error": LAST_ERROR, "elapsed_ms": LAST_ELAPSED_MS}


def health() -> dict:
    """体检：WeKnora 服务、知识库与文档数（不抛异常）。"""
    info = {"base": BASE, "kb_id": KB_ID, "service_ok": False, "kb_ok": False,
            "docs": 0, "chunks": 0, "rerank": RERANK, "error": ""}
    try:
        _get(f"{BASE.rsplit('/api', 1)[0]}/health", {"Accept": "application/json"}, 5)
        info["service_ok"] = True
        kb = _get(f"{BASE}/knowledge-bases/{KB_ID}", _wk_headers(), 10).get("data") or {}
        info["kb_ok"] = bool(kb.get("id"))
        info["docs"] = int(kb.get("knowledge_count") or 0)
        info["chunks"] = int(kb.get("chunk_count") or 0)
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(health(), ensure_ascii=False, indent=1))
    for q in sys.argv[1:] or ["老小区更换电梯能用维修基金吗？"]:
        r = search_policy_full(q)
        print(f"\nQ: {q}  ({r['elapsed_ms']}ms, error={r['error'] or '-'})")
        for i, h in enumerate(r["results"], 1):
            print(f"  {i}. [{h['score']:.6f}] {h['title']}\n     {h['url']}\n     {h['snippet'][:100]}...")
