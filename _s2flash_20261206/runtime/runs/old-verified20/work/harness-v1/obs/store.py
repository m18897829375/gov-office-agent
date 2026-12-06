"""观测存储（D1）：SQLAlchemy 2.0 + SQLite（WAL），四张表。

与 `review/store.py` 同一建库范式（`DeclarativeBase` / `NullPool` / WAL pragma /
`create_engine("sqlite:///...")` / `sessionmaker(expire_on_commit=False)`）。

表（任务书 §5.1，`obs_metrics` 另加自增主键，见 README「与任务书的差异」）：

- `obs_spans`：8 类 span（http / task / step / phase / tool / llm / approval / revision），
  `span_id` 由 `(trace_id, kind, source, key)` 哈希而来，因此**重复摄取幂等**；
- `obs_links`：DSH callId ↔ 网关 callId 的 join 结果（D1 只建表，D4 才写）；
- `obs_metrics`：数值指标（key-value，`ts` 为 epoch ns）；
- `obs_events`：离散事件（`id` 由调用方给，重放幂等）。

`upsert_span` 的合并语义（同 `span_id` 再次写入时**不覆盖**而是合并）：

- `source_refs_json` 追加去重；
- `attrs` 浅合并（新值覆盖同名键）；
- `start_ns` 取最小、`end_ns` 取最大（None 不参与）；
- `status` 取"更严重"者：`error > invalid > 其它`；
- `name/kind/trace_id/parent_span_id/task_id/tenant_id/revision` 先到先得（None 可被补）。
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator, TypeVar

from sqlalchemy import (
    Float,
    Index,
    Integer,
    String,
    Text,
    create_engine,
    delete,
    event,
    func,
    select,
)
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import NullPool

from .pii import scrub_attrs

#: 8 类 span（固定闭集；写入时校验，未知 kind 直接报错而不是静默入库）
KINDS: tuple[str, ...] = (
    "http",
    "task",
    "step",
    "phase",
    "tool",
    "llm",
    "approval",
    "revision",
)

#: status 严重度：合并时取最大。`pending` 低于 `ok`，这样后到的完成态能升级"进行中"。
_STATUS_RANK: dict[str, int] = {
    "pending": 0,
    "ok": 1,
    "invalid": 4,
    "error": 5,
}


def canonical_json(obj: Any) -> str:
    """与 `gov_harness.models.canonical_json` 同口径：UTF-8 原文、键序稳定、无空格。"""
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )


def make_span_id(trace_id: str, kind: str, source: str, key: str) -> str:
    """确定性 span id：`sha256(trace_id, kind, source, key)[:16]`。

    同一份证据重复摄取得到同一 `span_id`，是"重复摄取不产生重复 span"的唯一依赖。
    `source` 区分证据来源（gov / journal / llm / http / dsh-event / dsh-session /
    exec-audit / approval-audit / synthetic），因此不同来源天然不会互相覆盖。
    """
    import hashlib

    payload = "\x1f".join((str(trace_id), str(kind), str(source), str(key)))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class Base(DeclarativeBase):
    pass


class SpanRow(Base):
    __tablename__ = "obs_spans"
    __table_args__ = (
        Index("ix_obs_spans_trace_kind", "trace_id", "kind"),
        Index("ix_obs_spans_task", "task_id"),
    )

    span_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(160), default="")
    parent_span_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    kind: Mapped[str] = mapped_column(String(16))
    start_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    end_ns: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    task_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tenant_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attrs_json: Mapped[str] = mapped_column(Text, default="{}")
    source_refs_json: Mapped[str] = mapped_column(Text, default="[]")
    seq_in_source: Mapped[int | None] = mapped_column(Integer, nullable=True)


class LinkRow(Base):
    __tablename__ = "obs_links"
    __table_args__ = (Index("ix_obs_links_dsh_call", "dsh_call_id"),)

    trace_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    gateway_call_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    dsh_session_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    dsh_call_id: Mapped[str | None] = mapped_column(String(160), nullable=True)
    args_digest: Mapped[str | None] = mapped_column(String(80), nullable=True)
    join_kind: Mapped[str] = mapped_column(String(32), default="unmatched")
    join_method: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence_json: Mapped[str] = mapped_column(Text, default="{}")


class MetricRow(Base):
    __tablename__ = "obs_metrics"
    __table_args__ = (Index("ix_obs_metrics_name_ts", "name", "ts"),)

    # 任务书只列了 4 列；SQLAlchemy ORM 需要主键，这里补自增 id（不改语义）
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(160))
    value: Mapped[float] = mapped_column(Float)
    ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    labels_json: Mapped[str] = mapped_column(Text, default="{}")


class EventRow(Base):
    __tablename__ = "obs_events"

    id: Mapped[str] = mapped_column(String(160), primary_key=True)
    trace_id: Mapped[str] = mapped_column(String(160), default="")
    ts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    name: Mapped[str] = mapped_column(String(160), default="")
    payload_json: Mapped[str] = mapped_column(Text, default="{}")


def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
    cur = dbapi_connection.cursor()
    try:
        cur.execute("PRAGMA journal_mode=WAL")
        # 并发摄取（多个 ingest 进程/线程写同一个库）时的等待上限：
        # 5s 在 8 写者 × 完整 run 摄取下不够，会直接 `database is locked`。
        cur.execute("PRAGMA busy_timeout=30000")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA foreign_keys=ON")
    finally:
        cur.close()


#: 进程内写锁：同一进程里多个线程（ingest 的线程池、obs API）写同一个 store 时，
#: 先串行化再做「读-改-写」，避免 ORM 层的 lost-update。
_WRITE_LOCK = threading.RLock()

#: SQLite 写冲突的可重试错误（`database is locked` / `database table is locked`）
_LOCK_HINTS = ("database is locked", "database table is locked", "database schema is locked")

T = TypeVar("T")


def _is_lock_error(exc: BaseException) -> bool:
    text = str(exc).lower()
    return isinstance(exc, OperationalError) and any(hint in text for hint in _LOCK_HINTS)


def with_write_retry(
    fn: Callable[[], T], *, attempts: int = 6, retry_integrity: bool = False
) -> T:
    """写事务重试：锁冲突指数退避；其它异常（含 IntegrityError）原样抛出。

    SQLite 的 WAL 允许多读者 + 单写者：并发写者要么等到 `busy_timeout` 拿到写锁，
    要么报 `database is locked`。重试把后者收敛成"等一会儿再写"，不掩盖真实错误。

    `retry_integrity=True` 仅用于 upsert：并发下两个写者同时"查不到→插入"，
    后到的那个会撞主键；这不是数据损坏，回滚后重试会走"已存在→合并"分支。
    """
    delay = 0.05
    for attempt in range(1, attempts + 1):
        try:
            with _WRITE_LOCK:
                return fn()
        except OperationalError as exc:
            if not _is_lock_error(exc) or attempt >= attempts:
                raise
        except IntegrityError:
            if not retry_integrity or attempt >= attempts:
                raise
        time.sleep(delay)
        delay = min(delay * 2, 1.0)
    raise RuntimeError("unreachable")  # pragma: no cover


def _loads(text: str, fallback: Any) -> Any:
    try:
        value = json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return fallback
    return value if isinstance(value, type(fallback)) else fallback


def _status_rank(status: str | None) -> int:
    return _STATUS_RANK.get(str(status or ""), 0)


def _min_ns(a: int | None, b: int | None) -> int | None:
    if a is None:
        return b
    if b is None:
        return a
    return min(int(a), int(b))


def _max_ns(a: int | None, b: int | None) -> int | None:
    if a is None:
        return b
    if b is None:
        return a
    return max(int(a), int(b))


class ObsStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(
            f"sqlite:///{self.path}",
            connect_args={"check_same_thread": False, "timeout": 5.0},
            poolclass=NullPool,
            future=True,
        )
        event.listen(self.engine, "connect", _set_sqlite_pragma)
        Base.metadata.create_all(self.engine)
        self._sessionmaker = sessionmaker(
            bind=self.engine, expire_on_commit=False, future=True
        )

    def close(self) -> None:
        self.engine.dispose()

    @contextmanager
    def session(self) -> Iterator[Any]:
        session = self._sessionmaker()
        try:
            yield session
        finally:
            session.close()

    # -- 写入 -----------------------------------------------------------
    def upsert_span(
        self,
        *,
        span_id: str,
        trace_id: str,
        kind: str,
        name: str,
        start_ns: int | None,
        end_ns: int | None,
        status: str = "ok",
        parent_span_id: str | None = None,
        task_id: str | None = None,
        tenant_id: str | None = None,
        revision: int | None = None,
        attrs: dict[str, Any] | None = None,
        source_ref: dict[str, Any] | str | None = None,
        seq_in_source: int | None = None,
    ) -> str:
        if kind not in KINDS:
            raise ValueError(f"unknown span kind: {kind!r} (allowed: {KINDS})")
        # G5：脱敏在 `canonical_json` 之前（先处理结构、后序列化）。
        # 放在 store 而不是各调用方，是为了让**任何**写入路径都被覆盖。
        attrs, _pii_hits = scrub_attrs(dict(attrs or {}))
        refs: list[Any] = []
        if source_ref is not None:
            refs.append(source_ref)

        def _write() -> None:
            with self.session() as s:
                row = s.get(SpanRow, span_id)
                if row is None:
                    row = SpanRow(
                        span_id=span_id,
                        trace_id=str(trace_id),
                        parent_span_id=parent_span_id,
                        name=str(name or ""),
                        kind=kind,
                        start_ns=start_ns,
                        end_ns=end_ns,
                        status=str(status or "ok"),
                        task_id=task_id,
                        tenant_id=tenant_id,
                        revision=revision,
                        attrs_json=canonical_json(attrs),
                        source_refs_json=canonical_json(refs),
                        seq_in_source=seq_in_source,
                    )
                    s.add(row)
                else:
                    existing_attrs = _loads(row.attrs_json, {})
                    existing_attrs.update(attrs)
                    row.attrs_json = canonical_json(existing_attrs)

                    existing_refs = _loads(row.source_refs_json, [])
                    seen = {canonical_json(item) for item in existing_refs}
                    for item in refs:
                        key = canonical_json(item)
                        if key not in seen:
                            seen.add(key)
                            existing_refs.append(item)
                    row.source_refs_json = canonical_json(existing_refs)

                    row.start_ns = _min_ns(row.start_ns, start_ns)
                    row.end_ns = _max_ns(row.end_ns, end_ns)
                    if _status_rank(status) > _status_rank(row.status):
                        row.status = str(status)
                    if row.parent_span_id is None:
                        row.parent_span_id = parent_span_id
                    if row.task_id is None:
                        row.task_id = task_id
                    if row.tenant_id is None:
                        row.tenant_id = tenant_id
                    if row.revision is None:
                        row.revision = revision
                    if row.seq_in_source is None:
                        row.seq_in_source = seq_in_source
                    if not row.trace_id:
                        row.trace_id = str(trace_id)
                    if not row.name and name:
                        row.name = str(name)
                s.commit()

        with_write_retry(_write, retry_integrity=True)
        return span_id

    def upsert_link(
        self,
        *,
        trace_id: str,
        gateway_call_id: str,
        dsh_session_id: str | None = None,
        dsh_call_id: str | None = None,
        args_digest: str | None = None,
        join_kind: str = "unmatched",
        join_method: str | None = None,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        if not gateway_call_id:
            raise ValueError("upsert_link requires gateway_call_id")
        evidence_given = evidence is not None
        evidence, _pii_hits = scrub_attrs(dict(evidence or {}))

        def _write() -> None:
            with self.session() as s:
                row = s.get(LinkRow, (str(trace_id), str(gateway_call_id)))
                if row is None:
                    s.add(
                        LinkRow(
                            trace_id=str(trace_id),
                            gateway_call_id=str(gateway_call_id),
                            dsh_session_id=dsh_session_id,
                            dsh_call_id=dsh_call_id,
                            args_digest=args_digest,
                            join_kind=join_kind or "unmatched",
                            join_method=join_method,
                            evidence_json=canonical_json(evidence),
                        )
                    )
                else:
                    if dsh_session_id is not None:
                        row.dsh_session_id = dsh_session_id
                    if dsh_call_id is not None:
                        row.dsh_call_id = dsh_call_id
                    if args_digest is not None:
                        row.args_digest = args_digest
                    if join_kind:
                        row.join_kind = join_kind
                    if join_method is not None:
                        row.join_method = join_method
                    if evidence_given:
                        merged = _loads(row.evidence_json, {})
                        merged.update(evidence)
                        row.evidence_json = canonical_json(merged)
                s.commit()

        with_write_retry(_write, retry_integrity=True)

    def add_metric(
        self,
        name: str,
        value: float,
        ts: int | None = None,
        labels: dict[str, Any] | None = None,
    ) -> None:
        labels, _pii_hits = scrub_attrs(dict(labels or {}))

        def _write() -> None:
            with self.session() as s:
                s.add(
                    MetricRow(
                        name=str(name),
                        value=float(value),
                        ts=int(ts) if ts is not None else time.time_ns(),
                        labels_json=canonical_json(labels),
                    )
                )
                s.commit()

        with_write_retry(_write, retry_integrity=True)

    def add_event(
        self,
        *,
        id: str,
        trace_id: str,
        ts: int | None,
        name: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """按 `id` 幂等：已存在的 id 不重写（事件是不可变事实）。"""
        payload, _pii_hits = scrub_attrs(dict(payload or {}))

        def _write() -> None:
            with self.session() as s:
                row = s.get(EventRow, str(id))
                if row is None:
                    s.add(
                        EventRow(
                            id=str(id),
                            trace_id=str(trace_id),
                            ts=int(ts) if ts is not None else None,
                            name=str(name),
                            payload_json=canonical_json(payload),
                        )
                    )
                    s.commit()
                else:
                    s.rollback()

        with_write_retry(_write, retry_integrity=True)

    # -- 读取 -----------------------------------------------------------
    @staticmethod
    def _span_dict(row: SpanRow) -> dict[str, Any]:
        start, end = row.start_ns, row.end_ns
        duration_ms: float | None = None
        if start is not None and end is not None:
            delta = int(end) - int(start)
            if delta >= 0:
                duration_ms = round(delta / 1_000_000, 3)
        return {
            "span_id": row.span_id,
            "trace_id": row.trace_id,
            "parent_span_id": row.parent_span_id,
            "name": row.name,
            "kind": row.kind,
            "start_ns": start,
            "end_ns": end,
            "status": row.status,
            "task_id": row.task_id,
            "tenant_id": row.tenant_id,
            "revision": row.revision,
            "attrs": _loads(row.attrs_json, {}),
            "source_refs": _loads(row.source_refs_json, []),
            "seq_in_source": row.seq_in_source,
            "duration_ms": duration_ms,
            "duration_available": duration_ms is not None,
        }

    def spans(
        self,
        trace_id: str | None = None,
        kind: str | None = None,
        task_id: str | None = None,
    ) -> list[dict[str, Any]]:
        stmt = select(SpanRow)
        if trace_id is not None:
            stmt = stmt.where(SpanRow.trace_id == trace_id)
        if kind is not None:
            stmt = stmt.where(SpanRow.kind == kind)
        if task_id is not None:
            stmt = stmt.where(SpanRow.task_id == task_id)
        stmt = stmt.order_by(
            SpanRow.trace_id,
            SpanRow.start_ns.is_(None),
            SpanRow.start_ns,
            SpanRow.kind,
            SpanRow.span_id,
        )
        with self.session() as s:
            rows = list(s.scalars(stmt))
        return [self._span_dict(row) for row in rows]

    def trace_ids(self) -> list[str]:
        stmt = select(SpanRow.trace_id).distinct().order_by(SpanRow.trace_id)
        with self.session() as s:
            return [str(value) for value in s.scalars(stmt)]

    def links(
        self, trace_id: str | None = None, join_kind: str | None = None
    ) -> list[dict[str, Any]]:
        stmt = select(LinkRow)
        if trace_id is not None:
            stmt = stmt.where(LinkRow.trace_id == trace_id)
        if join_kind is not None:
            stmt = stmt.where(LinkRow.join_kind == join_kind)
        stmt = stmt.order_by(LinkRow.trace_id, LinkRow.gateway_call_id)
        with self.session() as s:
            rows = list(s.scalars(stmt))
        return [
            {
                "trace_id": row.trace_id,
                "gateway_call_id": row.gateway_call_id,
                "dsh_session_id": row.dsh_session_id,
                "dsh_call_id": row.dsh_call_id,
                "args_digest": row.args_digest,
                "join_kind": row.join_kind,
                "join_method": row.join_method,
                "evidence": _loads(row.evidence_json, {}),
            }
            for row in rows
        ]

    def metrics(self, name: str | None = None) -> list[dict[str, Any]]:
        stmt = select(MetricRow)
        if name is not None:
            stmt = stmt.where(MetricRow.name == name)
        stmt = stmt.order_by(MetricRow.name, MetricRow.ts)
        with self.session() as s:
            rows = list(s.scalars(stmt))
        return [
            {
                "name": row.name,
                "value": row.value,
                "ts": row.ts,
                "labels": _loads(row.labels_json, {}),
            }
            for row in rows
        ]

    def events(self, trace_id: str | None = None) -> list[dict[str, Any]]:
        stmt = select(EventRow)
        if trace_id is not None:
            stmt = stmt.where(EventRow.trace_id == trace_id)
        stmt = stmt.order_by(EventRow.ts.is_(None), EventRow.ts, EventRow.id)
        with self.session() as s:
            rows = list(s.scalars(stmt))
        return [
            {
                "id": row.id,
                "trace_id": row.trace_id,
                "ts": row.ts,
                "name": row.name,
                "payload": _loads(row.payload_json, {}),
            }
            for row in rows
        ]

    def counts(self) -> dict[str, Any]:
        with self.session() as s:
            spans = int(s.scalar(select(func.count()).select_from(SpanRow)) or 0)
            traces = int(
                s.scalar(select(func.count(func.distinct(SpanRow.trace_id)))) or 0
            )
            kinds = {kind: 0 for kind in KINDS}
            for kind, count in s.execute(
                select(SpanRow.kind, func.count()).group_by(SpanRow.kind)
            ).all():
                kinds[str(kind)] = int(count)
            links = int(s.scalar(select(func.count()).select_from(LinkRow)) or 0)
            metrics = int(s.scalar(select(func.count()).select_from(MetricRow)) or 0)
            events = int(s.scalar(select(func.count()).select_from(EventRow)) or 0)
        return {
            "spans": spans,
            "traces": traces,
            "kinds": kinds,
            "links": links,
            "metrics": metrics,
            "events": events,
        }

    def drop_span_kinds(self) -> None:
        """清空 `obs_spans`（供重建）；不动 links / metrics / events。"""
        with self.session() as s:
            s.execute(delete(SpanRow))
            s.commit()


__all__ = [
    "KINDS",
    "Base",
    "EventRow",
    "LinkRow",
    "MetricRow",
    "ObsStore",
    "SpanRow",
    "canonical_json",
    "make_span_id",
]
