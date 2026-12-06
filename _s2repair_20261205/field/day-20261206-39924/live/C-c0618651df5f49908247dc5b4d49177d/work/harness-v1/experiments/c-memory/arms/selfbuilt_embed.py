#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 A2：自研 + 本地中文 embedding（BM25 与向量混合）。

动机：A1（纯 BM25）在"同义改写"查询上 recall 只有 0.17 —— 词面不重叠时 BM25 必然失效。
本臂用**本地** `BAAI/bge-small-zh-v1.5`（512 维，CPU 可跑）做语义召回，BM25 作为词面兜底：
    score = 0.8 * cosine + 0.2 * bm25_norm

模型来源：HF 镜像 `https://hf-mirror.com`（构建期下载，记录来源）；运行期不再联网。
"""
from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

from arms.selfbuilt import SelfBuiltMemory  # noqa: E402

MODEL_NAME = "BAAI/bge-small-zh-v1.5"


class SelfBuiltEmbeddingMemory(SelfBuiltMemory):
    arm = "A2_selfbuilt_embedding"

    def __init__(self, db_path: str | Path, model_name: str = MODEL_NAME) -> None:
        self._model = None
        self._model_name = model_name
        self._emb: dict[str, object] = {}
        super().__init__(db_path)
        self._reindex()
        self.tokens = 0  # 本地 embedding 不计 token（模型推理免费）

    # -- model ---------------------------------------------------------
    def _encoder(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self._model_name)
        return self._model

    def _encode(self, texts: list[str]):
        return self._encoder().encode(texts, normalize_embeddings=True, batch_size=16)

    # -- index ---------------------------------------------------------
    def _reindex(self) -> None:
        super()._reindex()
        rows = list(
            self.conn.execute(
                "SELECT row_id, topic, text, tags FROM memory_item WHERE status='approved'"
            )
        )
        self._emb = {}
        if rows:
            vecs = self._encode([f"{t} {x} {g}" for _, t, x, g in rows])
            for (row_id, _, _, _), v in zip(rows, vecs):
                self._emb[row_id] = v

    def _embed_one(self, row_id: str, topic: str, text: str, tags: str) -> None:
        self._emb[row_id] = self._encode([f"{topic} {text} {tags}"])[0]

    # -- API -----------------------------------------------------------
    def remember(self, tenant_id: str, topic: str, text: str, tags: list[str], fact_id: str) -> dict:
        res = super().remember(tenant_id, topic, text, tags, fact_id)
        row_id = f"{tenant_id}:{fact_id}"
        if res.get("status") in ("inserted", "superseded"):
            self._embed_one(row_id, topic, text, " ".join(tags))
        if res.get("superseded_id"):
            self._emb.pop(res["superseded_id"], None)
        return res

    def forget(self, tenant_id: str, topic: str) -> int:
        n = super().forget(tenant_id, topic)
        self._reindex()
        return n

    def recall(self, tenant_id: str, query: str, k: int = 5) -> list[dict]:
        allowed = [
            row_id
            for (row_id,) in self.conn.execute(
                "SELECT row_id FROM memory_item WHERE tenant_id=? AND status='approved'",
                (tenant_id,),
            )
        ]
        if not allowed:
            return []
        bm25 = self.index.score(query)
        top_bm25 = max(bm25.values()) if bm25 else 1.0
        qv = self._encode([query])[0]
        scored: list[tuple[str, float]] = []
        for row_id in allowed:
            v = self._emb.get(row_id)
            cos = float((qv * v).sum()) if v is not None else 0.0
            word = bm25.get(row_id, 0.0) / (top_bm25 or 1.0)
            scored.append((row_id, 0.8 * cos + 0.2 * word))
        scored.sort(key=lambda x: -x[1])
        out = []
        for row_id, s in scored[:k]:
            fact_id = self.conn.execute(
                "SELECT fact_id FROM memory_item WHERE row_id=?", (row_id,)
            ).fetchone()[0]
            out.append({"fact_id": fact_id, "score": round(s, 4)})
        return out
