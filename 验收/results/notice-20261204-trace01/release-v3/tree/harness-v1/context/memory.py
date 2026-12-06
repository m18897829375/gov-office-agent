#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""长期记忆产品层（C 子系统 / M5-b）。

依据
----
- `experiments/c-memory/report.md` §6：**A2 = 自研 + 本地 embedding 为默认，A1 = BM25
  为降级**（无 embedder 时返回 `proxy=True`）；不采用 Mem0（冲突计数不可得、依赖重、
  自动抽取与"candidate → 人工 approve"冲突）、不采用 Graphiti（需图数据库）。
- `02-缺口与工程项.md` §C：候选不入检索、冲突显式化、租户硬过滤、可降级、可审计。
- T5 记忆实验的失败教训：**冲突/近重复污染**必须显式治理，不能静默覆盖。

设计取舍（与实验实现的差异，写入 docstring 以便评审）
----------------------------------------------------
1. 状态机用 `proposed → approved | rejected`、`approved → superseded | forgotten`；
   仓库里的实验臂用的是 `candidate/approved/superseded/deleted`，本层按产品口径改名，
   语义一一对应（`candidate↔proposed`、`deleted↔forgotten`、`rejected` 为本层新增）。
2. **不做 LLM 自动抽取**：写入只有 `remember`（proposed）→ `approve` 一条路，
   自动抽取留给上层的 candidate 生成器（人工 approve 是强制门）。
3. **embedder 只定义端口**：产品层不引入 torch/transformers；A2 的 bge 实现作为可选
   适配器随离线包 vendor（见 `deploy/` 的"本包不含"清单）。
4. `recall` 的租户过滤在 **SQL 层**（`WHERE tenant_id = ?`），不是取回后再过滤。
5. 单条记忆的 `(tenant_id, topic)` 在 **approved 状态下唯一**：要换值必须走
   `supersede`，否则 `approve` 抛 `MemoryConflictError`。
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import struct
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

__all__ = [
    "Conflict",
    "Embedder",
    "InvalidTransition",
    "MemoryStore",
    "NotFound",
    "NullEmbedder",
    "ValidationError",
    "memory_lines",
]

# --------------------------------------------------------------------------- 错误

class MemoryError(Exception):
    """本模块所有错误的基类。"""


class ValidationError(MemoryError, ValueError):
    """入参非法。"""


class NotFound(MemoryError, KeyError):
    """条目不存在。"""


class InvalidTransition(MemoryError):
    """状态机非法转换。"""


class Conflict(MemoryError):
    """冲突：同 (tenant, topic) 已有 approved 且内容不同。"""


# --------------------------------------------------------------------------- 状态机

STATUSES: tuple[str, ...] = ("proposed", "approved", "rejected", "superseded", "forgotten")

ALLOWED_TRANSITIONS: Mapping[str, frozenset[str]] = {
    "proposed": frozenset({"approved", "rejected"}),
    "approved": frozenset({"superseded", "forgotten"}),
    "rejected": frozenset(),
    "superseded": frozenset(),
    "forgotten": frozenset(),
}

_LIVE_STATUSES: tuple[str, ...] = ("approved",)


def _check_transition(current: str, target: str) -> None:
    allowed = ALLOWED_TRANSITIONS.get(current, frozenset())
    if target not in allowed:
        raise InvalidTransition(f"illegal transition: {current} -> {target}")


# --------------------------------------------------------------------------- embedder

class Embedder(Protocol):
    """向量化端口。实现须声明 ``name`` 与 ``dims``。"""

    name: str
    dims: int

    def embed(self, text: str) -> Sequence[float]:  # pragma: no cover - 协议
        ...


class NullEmbedder:
    """不做向量化：``recall`` 退化为纯 BM25 并标 ``proxy=True``。"""

    name = "null"
    dims = 0

    def embed(self, text: str) -> Sequence[float]:  # noqa: ARG002 - 协议
        return ()


def _pack(vector: Sequence[float]) -> bytes | None:
    if not vector:
        return None
    return struct.pack(f"<{len(vector)}f", *[float(v) for v in vector])


def _unpack(blob: bytes | None) -> tuple[float, ...]:
    if not blob:
        return ()
    n = len(blob) // 4
    return struct.unpack(f"<{n}f", blob)


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


# --------------------------------------------------------------------------- 分词/BM25

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_ASCII_WORD = re.compile(r"[a-z0-9_]+")


def tokenize(text: str) -> list[str]:
    """CJK 用二元组、ASCII 用词；单字 CJK 保留为单字。"""

    if not text:
        return []
    low = text.lower()
    tokens: list[str] = []
    for run in _CJK_RUN.findall(low):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[i : i + 2] for i in range(len(run) - 1))
    tokens.extend(_ASCII_WORD.findall(low))
    return tokens


def bm25_scores(
    documents: Sequence[Sequence[str]], query: Sequence[str], *, k1: float = 1.5, b: float = 0.75
) -> list[float]:
    """标准 BM25（idf 用平滑公式），无依赖。"""

    if not documents:
        return []
    n = len(documents)
    avgdl = sum(len(d) for d in documents) / n or 1.0
    df: Counter[str] = Counter()
    for doc in documents:
        df.update(set(doc))
    out: list[float] = []
    for doc in documents:
        tf = Counter(doc)
        length = len(doc) or 1
        score = 0.0
        for term in query:
            if term not in tf:
                continue
            idf = math.log(1.0 + (n - df[term] + 0.5) / (df[term] + 0.5))
            denom = tf[term] + k1 * (1.0 - b + b * length / avgdl)
            score += idf * tf[term] * (k1 + 1.0) / denom
        out.append(score)
    return out


# --------------------------------------------------------------------------- 主类


class MemoryStore:
    """SQLite 长期记忆：候选 → 审批 → 检索（只取 approved）。

    Parameters
    ----------
    path:
        ``":memory:"`` 或数据库文件路径。
    embedder:
        可选向量化实现；``None`` 时纯 BM25（``proxy=True``）。
    vector_weight:
        混合检索里向量分的权重（0–1）；BM25 权重为 ``1 - vector_weight``。
    clock:
        可注入时钟，返回 ``datetime``（用于确定性测试）。
    """

    def __init__(
        self,
        path: str | Path = ":memory:",
        *,
        embedder: Embedder | None = None,
        vector_weight: float = 0.6,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if not 0.0 <= vector_weight <= 1.0:
            raise ValidationError("vector_weight must be within [0, 1]")
        self.path = str(path)
        self._embedder = embedder
        self.vector_weight = float(vector_weight)
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._con = sqlite3.connect(self.path if self.path != ":memory:" else ":memory:")
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            try:
                self._con.execute("PRAGMA journal_mode = WAL")
            except sqlite3.DatabaseError:  # pragma: no cover - 只读介质
                pass
        self._init_schema()

    # -- 生命周期 ----------------------------------------------------------

    def __enter__(self) -> "MemoryStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        try:
            self._con.close()
        except sqlite3.Error:  # pragma: no cover
            pass

    # -- schema ------------------------------------------------------------

    def _init_schema(self) -> None:
        with self._con:
            self._con.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_items (
                    id            TEXT PRIMARY KEY,
                    tenant_id     TEXT NOT NULL,
                    topic         TEXT NOT NULL,
                    text          TEXT NOT NULL,
                    status        TEXT NOT NULL,
                    version       INTEGER NOT NULL DEFAULT 1,
                    created_at    TEXT NOT NULL,
                    updated_at    TEXT NOT NULL,
                    actor         TEXT NOT NULL,
                    reason        TEXT NOT NULL DEFAULT '',
                    supersedes_id TEXT,
                    embedding     BLOB,
                    embed_model   TEXT
                )
                """
            )
            self._con.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_tenant_status"
                " ON memory_items (tenant_id, status)"
            )
            self._con.execute(
                "CREATE INDEX IF NOT EXISTS idx_memory_tenant_topic"
                " ON memory_items (tenant_id, topic)"
            )
            self._con.execute(
                """
                CREATE TABLE IF NOT EXISTS memory_audit (
                    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts          TEXT NOT NULL,
                    tenant_id   TEXT,
                    item_id     TEXT,
                    action      TEXT NOT NULL,
                    actor       TEXT NOT NULL,
                    before_json TEXT,
                    after_json  TEXT
                )
                """
            )

    # -- 内部工具 ----------------------------------------------------------

    def _now(self) -> str:
        return self._clock().isoformat(timespec="seconds")

    def _audit(
        self,
        action: str,
        *,
        tenant_id: str | None,
        item_id: str | None,
        actor: str,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
    ) -> None:
        self._con.execute(
            "INSERT INTO memory_audit (ts, tenant_id, item_id, action, actor, before_json, after_json)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                self._now(),
                tenant_id,
                item_id,
                action,
                actor,
                json.dumps(before, ensure_ascii=False, sort_keys=True) if before is not None else None,
                json.dumps(after, ensure_ascii=False, sort_keys=True) if after is not None else None,
            ),
        )

    @staticmethod
    def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        data = {k: row[k] for k in row.keys()}
        data["embedding"] = None  # 不把大字段回传给调用方
        return data

    def _get(self, item_id: str) -> dict[str, Any]:
        row = self._con.execute("SELECT * FROM memory_items WHERE id = ?", (item_id,)).fetchone()
        if row is None:
            raise NotFound(item_id)
        out = self._row(row)
        assert out is not None
        out["_embedding"] = row["embedding"]
        return out

    def _approved_for_topic(self, tenant_id: str, topic: str) -> dict[str, Any] | None:
        row = self._con.execute(
            "SELECT * FROM memory_items WHERE tenant_id = ? AND topic = ? AND status = 'approved'",
            (tenant_id, topic),
        ).fetchone()
        return self._row(row)

    @staticmethod
    def _require(value: Any, field: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValidationError(f"{field} must be a non-empty string")
        return value.strip()

    def _embedding_for(self, text: str) -> tuple[bytes | None, str | None]:
        if self._embedder is None or self._embedder.dims <= 0:
            return None, None
        vector = self._embedder.embed(text)
        return _pack(vector), self._embedder.name

    def _new_id(self) -> str:
        return "mem-" + uuid.uuid4().hex[:12]

    # -- 写入 --------------------------------------------------------------

    def remember(
        self,
        tenant_id: str,
        topic: str,
        text: str,
        *,
        actor: str = "system",
        source: str = "session",
        reason: str = "",
    ) -> dict[str, Any]:
        """登记一条**候选**记忆（``proposed``），不自动通过。

        返回 ``{"item", "conflict", "duplicate", "existing", "source"}``：
        - 同 ``(tenant, topic)`` 已有 approved 且文本不同 → ``conflict=True``，
          ``item=None``、``existing=旧条``，**不写库、不覆盖**；
        - 已有 approved 且文本相同，或已有同文本的 proposed → ``duplicate=True``，
          返回已有条目，不重复写。
        """

        tenant_id = self._require(tenant_id, "tenant_id")
        topic = self._require(topic, "topic")
        text = self._require(text, "text")
        actor = self._require(actor, "actor")

        existing = self._approved_for_topic(tenant_id, topic)
        if existing is not None:
            if existing["text"] == text:
                return {
                    "item": existing,
                    "conflict": False,
                    "duplicate": True,
                    "existing": existing,
                    "source": source,
                }
            return {
                "item": None,
                "conflict": True,
                "duplicate": False,
                "existing": existing,
                "source": source,
            }

        dup = self._con.execute(
            "SELECT * FROM memory_items WHERE tenant_id = ? AND topic = ? AND text = ?"
            " AND status = 'proposed'",
            (tenant_id, topic, text),
        ).fetchone()
        if dup is not None:
            item = self._row(dup)
            assert item is not None
            return {
                "item": item,
                "conflict": False,
                "duplicate": True,
                "existing": item,
                "source": source,
            }

        item_id = self._new_id()
        ts = self._now()
        blob, model = self._embedding_for(text)
        with self._con:
            self._con.execute(
                "INSERT INTO memory_items (id, tenant_id, topic, text, status, version,"
                " created_at, updated_at, actor, reason, supersedes_id, embedding, embed_model)"
                " VALUES (?, ?, ?, ?, 'proposed', 1, ?, ?, ?, ?, NULL, ?, ?)",
                (item_id, tenant_id, topic, text, ts, ts, actor, reason or source, blob, model),
            )
            self._audit(
                "memory.remembered",
                tenant_id=tenant_id,
                item_id=item_id,
                actor=actor,
                after={"topic": topic, "text": text, "status": "proposed", "source": source},
            )
        return {
            "item": self._get(item_id),
            "conflict": False,
            "duplicate": False,
            "existing": None,
            "source": source,
        }

    def approve(self, item_id: str, *, actor: str = "reviewer") -> dict[str, Any]:
        """``proposed → approved``；同 topic 已有不同文本的 approved 时抛冲突。"""

        actor = self._require(actor, "actor")
        item = self._get(item_id)
        _check_transition(item["status"], "approved")
        existing = self._approved_for_topic(item["tenant_id"], item["topic"])
        if existing is not None:
            if existing["id"] == item_id:  # pragma: no cover - 状态机已拦住
                return existing
            raise Conflict(
                f"approved item already exists for topic {item['topic']!r}: {existing['id']};"
                " use supersede() to replace it"
            )
        ts = self._now()
        with self._con:
            self._con.execute(
                "UPDATE memory_items SET status = 'approved', updated_at = ?, actor = ? WHERE id = ?",
                (ts, actor, item_id),
            )
            self._audit(
                "memory.approved",
                tenant_id=item["tenant_id"],
                item_id=item_id,
                actor=actor,
                before={"status": item["status"]},
                after={"status": "approved"},
            )
        return self._get(item_id)

    def reject(self, item_id: str, *, actor: str = "reviewer", reason: str = "") -> dict[str, Any]:
        """``proposed → rejected``（终态）。"""

        actor = self._require(actor, "actor")
        item = self._get(item_id)
        _check_transition(item["status"], "rejected")
        ts = self._now()
        with self._con:
            self._con.execute(
                "UPDATE memory_items SET status = 'rejected', updated_at = ?, actor = ?, reason = ?"
                " WHERE id = ?",
                (ts, actor, reason, item_id),
            )
            self._audit(
                "memory.rejected",
                tenant_id=item["tenant_id"],
                item_id=item_id,
                actor=actor,
                before={"status": item["status"]},
                after={"status": "rejected", "reason": reason},
            )
        return self._get(item_id)

    def supersede(
        self, tenant_id: str, topic: str, text: str, *, actor: str = "reviewer"
    ) -> dict[str, Any]:
        """显式替换：旧 approved → ``superseded``，新条直接 ``approved``（版本 +1）。

        没有既有 approved 时直接建立 v1 approved（审计里 ``before=None``）。
        文本与旧条相同则视为无变化（``changed=False``）。
        """

        tenant_id = self._require(tenant_id, "tenant_id")
        topic = self._require(topic, "topic")
        text = self._require(text, "text")
        actor = self._require(actor, "actor")

        old = self._approved_for_topic(tenant_id, topic)
        if old is not None and old["text"] == text:
            return {"item": old, "previous": old, "changed": False}

        item_id = self._new_id()
        ts = self._now()
        blob, model = self._embedding_for(text)
        version = int(old["version"]) + 1 if old is not None else 1
        with self._con:
            if old is not None:
                self._con.execute(
                    "UPDATE memory_items SET status = 'superseded', updated_at = ?, actor = ?"
                    " WHERE id = ?",
                    (ts, actor, old["id"]),
                )
                self._audit(
                    "memory.superseded",
                    tenant_id=tenant_id,
                    item_id=old["id"],
                    actor=actor,
                    before={"status": "approved", "text": old["text"]},
                    after={"status": "superseded", "replaced_by": item_id},
                )
            self._con.execute(
                "INSERT INTO memory_items (id, tenant_id, topic, text, status, version,"
                " created_at, updated_at, actor, reason, supersedes_id, embedding, embed_model)"
                " VALUES (?, ?, ?, ?, 'approved', ?, ?, ?, ?, '', ?, ?, ?)",
                (
                    item_id,
                    tenant_id,
                    topic,
                    text,
                    version,
                    ts,
                    ts,
                    actor,
                    old["id"] if old is not None else None,
                    blob,
                    model,
                ),
            )
            self._audit(
                "memory.superseded",
                tenant_id=tenant_id,
                item_id=item_id,
                actor=actor,
                before={"item": old["id"] if old is not None else None},
                after={"status": "approved", "version": version, "topic": topic, "text": text},
            )
        return {"item": self._get(item_id), "previous": old, "changed": True}

    def forget(self, tenant_id: str, topic: str, *, actor: str = "reviewer") -> int:
        """把该 topic 的 approved 条目标记为 ``forgotten``，返回影响条数。"""

        tenant_id = self._require(tenant_id, "tenant_id")
        topic = self._require(topic, "topic")
        actor = self._require(actor, "actor")
        rows = self._con.execute(
            "SELECT id FROM memory_items WHERE tenant_id = ? AND topic = ? AND status = 'approved'",
            (tenant_id, topic),
        ).fetchall()
        if not rows:
            return 0
        ts = self._now()
        with self._con:
            for row in rows:
                self._con.execute(
                    "UPDATE memory_items SET status = 'forgotten', updated_at = ?, actor = ?"
                    " WHERE id = ?",
                    (ts, actor, row["id"]),
                )
                self._audit(
                    "memory.forgotten",
                    tenant_id=tenant_id,
                    item_id=row["id"],
                    actor=actor,
                    before={"status": "approved"},
                    after={"status": "forgotten"},
                )
        return len(rows)

    # -- 读取 --------------------------------------------------------------

    def recall(
        self,
        tenant_id: str,
        query: str,
        *,
        k: int = 5,
        statuses: Sequence[str] = _LIVE_STATUSES,
        min_score: float = 0.0,
    ) -> list[dict[str, Any]]:
        """按 ``tenant_id`` **硬过滤**后检索，默认只取 ``approved``。

        返回 ``[{"item", "score", "bm25", "vector", "proxy"}]``；无 embedder 时
        ``proxy=True``（纯 BM25），有 embedder 时按 ``vector_weight`` 混合。
        """

        tenant_id = self._require(tenant_id, "tenant_id")
        statuses = tuple(statuses) or _LIVE_STATUSES
        bad = [s for s in statuses if s not in STATUSES]
        if bad:
            raise ValidationError(f"unknown statuses: {bad}")
        if k <= 0:
            raise ValidationError("k must be positive")

        placeholders = ",".join("?" for _ in statuses)
        rows = self._con.execute(
            f"SELECT * FROM memory_items WHERE tenant_id = ? AND status IN ({placeholders})",
            (tenant_id, *statuses),
        ).fetchall()
        if not rows:
            return []

        docs = [tokenize(f"{r['topic']} {r['text']}") for r in rows]
        q_tokens = tokenize(query or "")
        bm = bm25_scores(docs, q_tokens) if q_tokens else [0.0] * len(rows)
        max_bm = max(bm) if bm else 0.0

        proxy = self._embedder is None or self._embedder.dims <= 0
        vectors: list[float] = [0.0] * len(rows)
        q_vec: tuple[float, ...] = ()
        if not proxy and query:
            q_vec = tuple(float(x) for x in self._embedder.embed(query))  # type: ignore[union-attr]
            for idx, row in enumerate(rows):
                stored = _unpack(row["embedding"])
                if not stored and q_vec:
                    stored = tuple(float(x) for x in self._embedder.embed(  # type: ignore[union-attr]
                        f"{row['topic']} {row['text']}"
                    ))
                    with self._con:
                        self._con.execute(
                            "UPDATE memory_items SET embedding = ?, embed_model = ? WHERE id = ?",
                            (_pack(stored), self._embedder.name, row["id"]),  # type: ignore[union-attr]
                        )
                vectors[idx] = _cosine(q_vec, stored)

        weight = self.vector_weight if not proxy else 0.0
        out: list[dict[str, Any]] = []
        for idx, row in enumerate(rows):
            bm_norm = (bm[idx] / max_bm) if max_bm > 0 else 0.0
            vector_score = vectors[idx]
            score = (1.0 - weight) * bm_norm + weight * vector_score
            if score < min_score:
                continue
            item = self._row(row)
            assert item is not None
            out.append(
                {
                    "item": item,
                    "score": round(score, 6),
                    "bm25": round(bm_norm, 6),
                    "vector": round(vector_score, 6),
                    "proxy": proxy,
                }
            )
        out.sort(key=lambda r: (-r["score"], r["item"]["id"]))
        return out[:k]

    def audit(
        self, *, tenant_id: str | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """不可变事件序列（按 ``seq`` 升序），可按租户过滤。"""

        sql = "SELECT * FROM memory_audit"
        params: list[Any] = []
        if tenant_id is not None:
            sql += " WHERE tenant_id = ?"
            params.append(tenant_id)
        sql += " ORDER BY seq ASC LIMIT ?"
        params.append(int(limit))
        rows = self._con.execute(sql, params).fetchall()
        out = []
        for row in rows:
            out.append(
                {
                    "seq": row["seq"],
                    "ts": row["ts"],
                    "tenant_id": row["tenant_id"],
                    "item_id": row["item_id"],
                    "action": row["action"],
                    "actor": row["actor"],
                    "before": json.loads(row["before_json"]) if row["before_json"] else None,
                    "after": json.loads(row["after_json"]) if row["after_json"] else None,
                }
            )
        return out

    def stats(self) -> dict[str, Any]:
        """各状态计数、租户数、冲突数、embedder 状态。"""

        counts = {s: 0 for s in STATUSES}
        for row in self._con.execute(
            "SELECT status, COUNT(*) AS n FROM memory_items GROUP BY status"
        ):
            counts[row["status"]] = row["n"]
        tenants = self._con.execute(
            "SELECT COUNT(DISTINCT tenant_id) AS n FROM memory_items"
        ).fetchone()["n"]
        superseded = self._con.execute(
            "SELECT COUNT(*) AS n FROM memory_items WHERE supersedes_id IS NOT NULL"
        ).fetchone()["n"]
        proxy = self._embedder is None or self._embedder.dims <= 0
        return {
            "items": counts,
            "tenants": tenants,
            "superseded_links": superseded,
            "conflicts_detected": superseded,
            "embedder": {"enabled": not proxy, "name": getattr(self._embedder, "name", "null")},
            "proxy": proxy,
        }


# --------------------------------------------------------------------------- 装配桥


def memory_lines(
    store: MemoryStore,
    tenant_id: str,
    query: str,
    *,
    max_items: int = 5,
    max_chars: int = 800,
) -> list[str]:
    """把 ``recall`` 结果压成装配用的短行（只含 approved、受条数/字符上限约束）。

    **租户过滤由 ``recall`` 在 SQL 层完成**，本函数不再接受跨租户参数；供
    ``context.assembler.assemble(memory=...)`` 直接使用。
    """

    lines: list[str] = []
    used = 0
    for hit in store.recall(tenant_id, query, k=max_items):
        item = hit["item"]
        line = f"{item['topic']}：{item['text']}"
        if used + len(line) > max_chars:
            break
        lines.append(line)
        used += len(line)
    return lines
