#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 A：自研基线（SQLite + 纯 Python BM25，零第三方依赖）。

接口（与设计文档一致）：
  remember(tenant_id, topic, text, tags, fact_id) -> dict(status, fact_id, superseded_id?)
  forget(tenant_id, topic) -> int                      # 返回被置 deleted 的条数
  recall(tenant_id, query, k=5) -> list[dict(fact_id, score)]
  stats() -> dict(conflicts_detected, tokens)

状态机：approved --supersede--> superseded；approved --forget--> deleted。
检索只取 `approved` 且 `tenant_id` 相同的行（租户硬隔离）。
"""
from __future__ import annotations

import math
import re
import sqlite3
from collections import Counter
from pathlib import Path

_ASCII = re.compile(r"[a-z0-9_]+")
_CJK = re.compile(r"[\u4e00-\u9fff]+")


def tokenize(text: str) -> list[str]:
    text = (text or "").lower()
    toks: list[str] = list(_ASCII.findall(text))
    for run in _CJK.findall(text):
        if len(run) == 1:
            toks.append(run)
        else:
            toks.extend(run[i : i + 2] for i in range(len(run) - 1))
    return toks


class BM25Index:
    def __init__(self, k1: float = 1.5, b: float = 0.75) -> None:
        self.k1, self.b = k1, b
        self.docs: dict[str, tuple[Counter, int]] = {}   # row_id -> (tf, len)
        self.df: Counter = Counter()

    def upsert(self, row_id: str, text: str) -> None:
        toks = tokenize(text)
        tf = Counter(toks)
        if row_id in self.docs:
            self.remove(row_id)
        self.docs[row_id] = (tf, len(toks))
        for t in tf:
            self.df[t] += 1

    def remove(self, row_id: str) -> None:
        old = self.docs.pop(row_id, None)
        if old:
            for t in old[0]:
                self.df[t] -= 1
                if self.df[t] <= 0:
                    del self.df[t]

    def score(self, query: str) -> dict[str, float]:
        n = len(self.docs)
        if n == 0:
            return {}
        avgdl = sum(dl for _, dl in self.docs.values()) / n
        qt = Counter(tokenize(query))
        out: dict[str, float] = {}
        for row_id, (tf, dl) in self.docs.items():
            s = 0.0
            for t, qn in qt.items():
                f = tf.get(t)
                if not f:
                    continue
                df = self.df.get(t, 0)
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                denom = f + self.k1 * (1 - self.b + self.b * dl / (avgdl or 1))
                s += idf * (f * (self.k1 + 1)) / (denom or 1) * qn
            if s > 0:
                out[row_id] = s
        return out


SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_item(
  row_id TEXT PRIMARY KEY,
  fact_id TEXT NOT NULL,
  tenant_id TEXT NOT NULL,
  topic TEXT NOT NULL,
  text TEXT NOT NULL,
  tags TEXT NOT NULL,
  status TEXT NOT NULL,            -- approved | superseded | deleted
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_mem_tenant_status ON memory_item(tenant_id, status, topic);
"""


class SelfBuiltMemory:
    arm = "A_selfbuilt"

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.executescript(SCHEMA)
        self.conn.commit()
        self.index = BM25Index()
        self.conflicts_detected = 0
        self.tokens = 0
        self._reindex()

    # -- internal ------------------------------------------------------
    def _reindex(self) -> None:
        self.index = BM25Index()
        for row_id, text, tags, topic in self.conn.execute(
            "SELECT row_id, text, tags, topic FROM memory_item WHERE status='approved'"
        ):
            self.index.upsert(row_id, f"{topic} {text} {tags}")

    # -- API -----------------------------------------------------------
    def remember(self, tenant_id: str, topic: str, text: str, tags: list[str], fact_id: str) -> dict:
        row = self.conn.execute(
            "SELECT row_id, text FROM memory_item WHERE tenant_id=? AND topic=? AND status='approved'",
            (tenant_id, topic),
        ).fetchone()
        if row:
            old_id, old_text = row
            if old_text == text:
                return {"status": "duplicate", "fact_id": fact_id}
            self.conn.execute(
                "UPDATE memory_item SET status='superseded' WHERE row_id=?", (old_id,)
            )
            self.index.remove(old_id)
            self.conflicts_detected += 1
            status, superseded = "superseded", old_id
        else:
            status, superseded = "inserted", None
        row_id = f"{tenant_id}:{fact_id}"
        self.conn.execute(
            "INSERT OR REPLACE INTO memory_item(row_id,fact_id,tenant_id,topic,text,tags,status,version,created_at)"
            " VALUES(?,?,?,?,?,?,?,1,datetime('now'))",
            (row_id, fact_id, tenant_id, topic, text, " ".join(tags), "approved"),
        )
        self.conn.commit()
        self.index.upsert(row_id, f"{topic} {text} {' '.join(tags)}")
        return {"status": status, "fact_id": fact_id, "superseded_id": superseded}

    def forget(self, tenant_id: str, topic: str) -> int:
        rows = self.conn.execute(
            "SELECT row_id FROM memory_item WHERE tenant_id=? AND topic=? AND status='approved'",
            (tenant_id, topic),
        ).fetchall()
        for (row_id,) in rows:
            self.conn.execute("UPDATE memory_item SET status='deleted' WHERE row_id=?", (row_id,))
            self.index.remove(row_id)
        self.conn.commit()
        return len(rows)

    def recall(self, tenant_id: str, query: str, k: int = 5) -> list[dict]:
        scores = self.index.score(query)
        if not scores:
            return []
        allowed = {
            row_id
            for (row_id,) in self.conn.execute(
                "SELECT row_id FROM memory_item WHERE tenant_id=? AND status='approved'", (tenant_id,)
            )
        }
        ranked = sorted(
            ((rid, s) for rid, s in scores.items() if rid in allowed), key=lambda x: -x[1]
        )[:k]
        out = []
        for row_id, s in ranked:
            fact_id = self.conn.execute(
                "SELECT fact_id FROM memory_item WHERE row_id=?", (row_id,)
            ).fetchone()[0]
            out.append({"fact_id": fact_id, "score": round(s, 4)})
        return out

    def stats(self) -> dict:
        return {"conflicts_detected": self.conflicts_detected, "tokens": self.tokens}

    def close(self) -> None:
        self.conn.close()
