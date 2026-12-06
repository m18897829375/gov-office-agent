#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 B：Mem0（2.2.1）——LLM 走本地 moe-a3b@6017，embedder 走本地 bge-small-zh。

说明（如实）：
- Mem0 的 `add()` 会调用 LLM 做事实抽取/去重，因此**每次写入有一次 LLM 调用**；
- `search()` 用向量检索（embedder 本地推理，不产生 LLM token）；
- 冲突治理与"按 topic 精确 forget"不是 Mem0 的显式 API：本臂尽力映射并在结果里如实标注
  `conflict_detection: null (not exposed)`、`forget: best-effort via delete`。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

BASE_URL = "http://127.0.0.1:6017/v1"
MODEL = "moe-a3b"
EMBED_MODEL = "BAAI/bge-small-zh-v1.5"


class Mem0Arm:
    arm = "B_mem0"

    def __init__(self, workdir: str | Path, infer: bool = False) -> None:
        self.infer = infer
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        os.environ["HF_HUB_OFFLINE"] = "1"          # 模型已缓存；避免每次调用都去探网（实测每次会卡 30s）
        os.environ["TRANSFORMERS_OFFLINE"] = "1"
        os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
        os.environ["MEM0_TELEMETRY"] = "false"
        os.environ["ANONYMIZED_TELEMETRY"] = "False"
        os.environ["HF_HOME"] = os.path.expanduser("~/.cache/huggingface")
        os.environ["MEM0_DIR"] = str(workdir / "mem0-home")
        Path(os.environ["MEM0_DIR"]).mkdir(parents=True, exist_ok=True)

        from mem0 import Memory

        config = {
            "llm": {
                "provider": "openai",
                "config": {
                    "model": MODEL,
                    "openai_base_url": BASE_URL,
                    "api_key": "local-vllm",
                    "temperature": 0.0,
                    "max_tokens": 800,
                },
            },
            "embedder": {
                "provider": "huggingface",
                "config": {"model": EMBED_MODEL, "embedding_dims": 512},
            },
            "vector_store": {
                "provider": "qdrant",
                "config": {
                    "path": str(workdir / "qdrant"),
                    "collection_name": "gov_mem",
                    # 关键：Qdrant 的向量维度默认 1536（OpenAI），必须与局部 embedder 的 512 对齐
                    "embedding_model_dims": 512,
                },
            },
            "version": "v1.1",
        }
        self.memory = Memory.from_config(config)
        self.workdir = workdir
        self.conflicts_detected = 0
        self.llm_calls = 0
        self.tokens = 0
        self._fact_index: dict[str, str] = {}

    # -- API -----------------------------------------------------------
    def remember(self, tenant_id: str, topic: str, text: str, tags: list[str], fact_id: str) -> dict:
        payload = f"[{topic}] {text}"
        before = self._count(tenant_id)
        t0 = time.perf_counter()
        self.memory.add(
            payload,
            user_id=tenant_id,
            metadata={"fact_id": fact_id, "topic": topic, "tags": ",".join(tags)},
            infer=self.infer,
        )
        if self.infer:
            self.llm_calls += 1
        after = self._count(tenant_id)
        status = "inserted" if after > before else "duplicate_or_merged"
        self._fact_index[fact_id] = payload
        return {"status": status, "fact_id": fact_id, "latency_s": round(time.perf_counter() - t0, 3)}

    def forget(self, tenant_id: str, topic: str) -> int:
        # 尽力而为：先按 tenant 取出全部，再按 metadata.topic 过滤删除
        items = self._all(tenant_id)
        n = 0
        for it in items:
            meta = (it.get("metadata") or {}) if isinstance(it, dict) else {}
            if meta.get("topic") == topic:
                try:
                    self.memory.delete(it.get("id"))
                    n += 1
                except Exception:
                    pass
        return n

    def recall(self, tenant_id: str, query: str, k: int = 5) -> list[dict]:
        res = self.memory.search(query, top_k=k, filters={"user_id": tenant_id}) or {}
        items = res.get("results", res) if isinstance(res, dict) else res
        out = []
        for it in items or []:
            meta = (it.get("metadata") or {}) if isinstance(it, dict) else {}
            fid = meta.get("fact_id")
            if fid:
                out.append({"fact_id": fid, "score": round(float(it.get("score") or 0), 4)})
        return out

    def stats(self) -> dict:
        return {
            "conflicts_detected": None,
            "conflict_note": "Mem0 不暴露冲突计数；仅能通过条数变化推断 merge",
            "llm_calls": self.llm_calls,
            "tokens": self.tokens,
        }

    def _all(self, tenant_id: str) -> list:
        res = self.memory.get_all(filters={"user_id": tenant_id}, top_k=1000) or []
        items = res.get("results", res) if isinstance(res, dict) else res
        return list(items or [])

    def _count(self, tenant_id: str) -> int:
        return len(self._all(tenant_id))

    def close(self) -> None:
        return None
