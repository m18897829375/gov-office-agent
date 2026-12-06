"""状态服务（L 子系统）：SQLAlchemy 2.0 定义业务 7 表 + 可靠性记账表。

裁决 D1：持久化用 SQLAlchemy（MIT，本机 2.0.48）——**不手写 CREATE TABLE**。
裁决 D5：轨迹 NDJSON 落盘；SQLite 侧只存摘要（本文件把 `result_digest`/`tokens`
追加到 `tool_calls` 两列，表数仍为 04 §3.3 规定的 7 张业务表）。

04 §3.3 之外的内部/可靠性记账表（均有带日期修订说明）：
- `id_sequence`（第 8 张，T15/E146）：跨重启 ID 原子分配；
- `dead_letters`（第 9 张，T21/E151）：自动补偿失败或无法补偿时的人工接管凭据。

幂等表 `idempotency.result_json` 里存的是状态信封（不额外加列）：
`{"status":"claimed|executed|committed","tool":...,"args_digest":...,"result":...,"result_digest":...}`
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from sqlalchemy import (
    DateTime,
    Integer,
    ForeignKey,
    UniqueConstraint,
    String,
    Text,
    create_engine,
    event,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from .models import (
    ApprovalStatus,
    CallStatus,
    Clock,
    ErrorKind,
    SideEffect,
    TaskStatus,
    Verdict,
    canonical_json,
)


class Base(DeclarativeBase):
    pass


class TaskRow(Base):
    __tablename__ = "tasks"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(String(64), index=True)
    user_id: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(24), index=True)


class StepRow(Base):
    __tablename__ = "steps"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(24))
    checkpoint_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class ToolCallRow(Base):
    __tablename__ = "tool_calls"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    step: Mapped[int] = mapped_column(Integer)
    tool: Mapped[str] = mapped_column(String(128))
    args_digest: Mapped[str] = mapped_column(String(80))
    verdict: Mapped[str] = mapped_column(String(24))
    approval_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(24), index=True)
    error_kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # D5：轨迹摘要落 SQLite 的最小集合（不属于 04 §3.3 的列，但保持 7 张表不变）
    result_digest: Mapped[str | None] = mapped_column(String(80), nullable=True)
    tokens: Mapped[int] = mapped_column(Integer, default=0)


class ApprovalRow(Base):
    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tool_call_id: Mapped[str] = mapped_column(String(64), index=True)
    status: Mapped[str] = mapped_column(String(24), index=True)
    requester: Mapped[str] = mapped_column(String(64))
    approver: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    args_digest: Mapped[str] = mapped_column(String(80))


class IdempotencyRow(Base):
    __tablename__ = "idempotency"

    key: Mapped[str] = mapped_column(String(256), primary_key=True)
    tool: Mapped[str] = mapped_column(String(128))
    args_digest: Mapped[str] = mapped_column(String(80))
    result_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class JournalRow(Base):
    __tablename__ = "journal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    step: Mapped[int] = mapped_column(Integer)
    phase: Mapped[str] = mapped_column(String(16))
    payload_digest: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class JournalEventRow(Base):
    """可重放事件；旧 journal 行在核对原 NDJSON 后补入。"""
    __tablename__ = "journal_event"
    __table_args__ = (UniqueConstraint("task_id", "call_id", "phase"),)

    id: Mapped[int] = mapped_column(ForeignKey("journal.id"), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    call_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    phase: Mapped[str] = mapped_column(String(16))
    line: Mapped[str] = mapped_column(Text)


class JournalProjectionRow(Base):
    """已 fsync 的 NDJSON 前缀；文件变化或未完成事务时重新核对。"""
    __tablename__ = "journal_projection"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    last_id: Mapped[int] = mapped_column(Integer)
    signature: Mapped[str] = mapped_column(Text)


class AuditIndexRow(Base):
    __tablename__ = "audit_index"

    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kind: Mapped[str] = mapped_column(String(32), index=True)
    hash: Mapped[str] = mapped_column(String(80))
    prev_hash: Mapped[str] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime)


class IdSequenceRow(Base):
    """ID 分配器（T15）：`kind` → 下个待分配序号。

    这是 04 §3.3 之外的**内部记账表**（第 8 张），用途只有一个：把 ID 生成从
    进程内计数器变成**持久化 + 原子**分配，使崩溃重启后的新 ID 不会回退到
    `tc-0001` 与已落库主键冲突。
    """

    __tablename__ = "id_sequence"

    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    next: Mapped[int] = mapped_column("next", Integer, nullable=False)


class DeadLetterRow(Base):
    """死信队列（T21）：自动补偿失败或无法补偿时，留下**可人工接管**的凭据。

    这是 04 §3.3 之外的**可靠性记账表**（第 9 张，2026-11-24 依据 E151 修订）。
    `status ∈ open|resolved`；`resolve_dead_letter` 把解决方式追加进 `reason`
    （保持列集与文档一致，不额外加列）。
    """

    __tablename__ = "dead_letters"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(64), index=True)
    step: Mapped[int] = mapped_column(Integer)
    tool: Mapped[str] = mapped_column(String(128))
    reason: Mapped[str] = mapped_column(Text)
    payload_digest: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(24), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


# kind → (表名, 主键列)：用于旧库播种（扫出现有最大编号）
_ID_SEQUENCE_SOURCES: dict[str, tuple[str, str]] = {
    "task": ("tasks", "id"),
    "tc": ("tool_calls", "id"),
    "ap": ("approvals", "id"),
    "dl": ("dead_letters", "id"),
}


@dataclass(frozen=True)
class ClaimOutcome:
    """幂等键占用结果。status ∈ claimed / hit / inflight / conflict。"""

    status: str
    envelope: Mapping[str, Any] | None = None
    existing_args_digest: str | None = None
    existing_tool: str | None = None

    @property
    def is_conflict(self) -> bool:
        return self.status == "conflict"

    @property
    def is_hit(self) -> bool:
        return self.status == "hit"


class IdempotencyConflict(RuntimeError):
    """同 key 异 args（或异工具）：不得复用旧结果。"""


class StateStore:
    def __init__(self, db_path: str | Path, clock: Clock) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self.engine = create_engine(
            f"sqlite:///{self.db_path.as_posix()}",
            future=True,
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(self.engine, "connect")
        def _sqlite_pragmas(dbapi_conn: Any, _record: Any) -> None:  # pragma: no cover - 驱动回调
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL")
            cur.execute("PRAGMA busy_timeout=5000")
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

        # Multiple worker processes may also be the first to open an old database.
        with self.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            Base.metadata.create_all(conn)
        self._session = sessionmaker(bind=self.engine, expire_on_commit=False, future=True)
        self._seq_seeded: set[str] = set()
        # 打开已存在但无 id_sequence 的旧库时，按现有最大编号播种（T15）
        for kind in _ID_SEQUENCE_SOURCES:
            self._seed_sequence(kind)
            self._seq_seeded.add(kind)

    # -- id sequences（持久化 ID 分配，T15）-----------------------------
    def _seed_sequence(self, kind: str) -> None:
        """为 kind 播种 `id_sequence`（幂等：已有行就保留）。

        播种规则：扫 `<kind>-####` 形式的现有主键取最大编号 + 1；无历史则 1。
        """
        seed = 1
        source = _ID_SEQUENCE_SOURCES.get(kind)
        if source is not None:
            table, column = source
            with self.engine.connect() as conn:
                rows = conn.execute(text(f"SELECT {column} AS v FROM {table}")).all()
            prefix = f"{kind}-"
            highest = 0
            for (value,) in rows:
                token = str(value)
                if not token.startswith(prefix):
                    continue
                tail = token[len(prefix):]
                if tail.isdigit():
                    highest = max(highest, int(tail))
            seed = highest + 1
        with self.engine.begin() as conn:
            conn.execute(
                text("INSERT OR IGNORE INTO id_sequence(kind, next) VALUES (:kind, :nxt)"),
                {"kind": kind, "nxt": seed},
            )

    def next_id(self, kind: str) -> int:
        """原子分配下一个序号（跨进程/重启持久）。

        事务内 `INSERT OR IGNORE`（保证行存在）+ `UPDATE ... RETURNING next`
        （单条原子自增；`next` 语义 = 下个待分配值，返回值减 1 即本次分配值）。
        """
        if kind not in self._seq_seeded:
            self._seed_sequence(kind)
            self._seq_seeded.add(kind)
        with self.engine.begin() as conn:
            conn.execute(
                text("INSERT OR IGNORE INTO id_sequence(kind, next) VALUES (:kind, 1)"),
                {"kind": kind},
            )
            row = conn.execute(
                text(
                    "UPDATE id_sequence SET next = next + 1 "
                    "WHERE kind = :kind RETURNING next"
                ),
                {"kind": kind},
            ).first()
            if row is None:  # pragma: no cover - INSERT 成功后不可能缺失
                raise RuntimeError(f"id_sequence row missing for kind={kind!r}")
        return int(row[0]) - 1

    def id_sequence_state(self, kind: str) -> int | None:
        """只读观测：`kind` 下个待分配值（缺行返回 None）。"""
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT next FROM id_sequence WHERE kind = :kind"), {"kind": kind}
            ).first()
        return None if row is None else int(row[0])

    # -- 内部工具 ------------------------------------------------------
    def session(self) -> Session:
        return self._session()

    def close(self) -> None:
        self.engine.dispose()

    @staticmethod
    def _row_to_dict(row: Any, fields: Iterable[str]) -> dict[str, Any]:
        return {f: getattr(row, f) for f in fields}

    # -- tasks ---------------------------------------------------------
    def create_task(self, task_id: str, tenant_id: str, user_id: str) -> str:
        with self._session.begin() as s:
            s.add(
                TaskRow(
                    id=task_id,
                    tenant_id=tenant_id,
                    user_id=user_id,
                    created_at=self._clock.now(),
                    status=TaskStatus.RUNNING.value,
                )
            )
        return task_id

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self._session() as s:
            row = s.get(TaskRow, task_id)
            if row is None:
                return None
            return self._row_to_dict(
                row, ("id", "tenant_id", "user_id", "created_at", "status")
            )

    def set_task_status(self, task_id: str, status: TaskStatus) -> None:
        with self._session.begin() as s:
            row = s.get(TaskRow, task_id)
            if row is None:
                raise KeyError(f"task not found: {task_id}")
            row.status = status.value

    def task_status(self, task_id: str) -> str | None:
        task = self.get_task(task_id)
        return task["status"] if task else None

    # -- steps ---------------------------------------------------------
    def begin_step(self, step_id: str, task_id: str, seq: int, checkpoint: Mapping[str, Any] | None = None) -> str:
        with self._session.begin() as s:
            s.add(
                StepRow(
                    id=step_id,
                    task_id=task_id,
                    seq=seq,
                    status="running",
                    checkpoint_json=canonical_json(dict(checkpoint)) if checkpoint else None,
                    updated_at=self._clock.now(),
                )
            )
        return step_id

    def finish_step(self, step_id: str, status: str, checkpoint: Mapping[str, Any] | None = None) -> None:
        with self._session.begin() as s:
            row = s.get(StepRow, step_id)
            if row is None:
                raise KeyError(f"step not found: {step_id}")
            row.status = status
            row.updated_at = self._clock.now()
            if checkpoint is not None:
                row.checkpoint_json = canonical_json(dict(checkpoint))

    def get_step(self, step_id: str) -> dict[str, Any] | None:
        with self._session() as s:
            row = s.get(StepRow, step_id)
            if row is None:
                return None
            return self._row_to_dict(
                row, ("id", "task_id", "seq", "status", "checkpoint_json", "updated_at")
            )

    # -- tool calls ----------------------------------------------------
    def record_tool_call(
        self,
        call_id: str,
        *,
        task_id: str,
        step: int,
        tool: str,
        args_digest: str,
        verdict: Verdict,
        status: CallStatus,
        approval_id: str | None = None,
        error_kind: ErrorKind | None = None,
    ) -> str:
        with self._session.begin() as s:
            s.add(
                ToolCallRow(
                    id=call_id,
                    task_id=task_id,
                    step=step,
                    tool=tool,
                    args_digest=args_digest,
                    verdict=verdict.value,
                    approval_id=approval_id,
                    status=status.value,
                    error_kind=error_kind.value if error_kind else None,
                    started_at=self._clock.now(),
                    ended_at=None,
                    result_digest=None,
                    tokens=0,
                )
            )
        return call_id

    _TOOL_CALL_FIELDS = {
        "approval_id",
        "verdict",
        "status",
        "error_kind",
        "ended_at",
        "started_at",
        "result_digest",
        "tokens",
    }

    def update_tool_call(self, call_id: str, **fields: Any) -> None:
        unknown = set(fields) - self._TOOL_CALL_FIELDS
        if unknown:
            raise KeyError(f"unknown tool_calls fields: {sorted(unknown)}")
        with self._session.begin() as s:
            row = s.get(ToolCallRow, call_id)
            if row is None:
                raise KeyError(f"tool call not found: {call_id}")
            for key, value in fields.items():
                if key == "status" and isinstance(value, CallStatus):
                    value = value.value
                if key == "error_kind" and isinstance(value, ErrorKind):
                    value = value.value
                setattr(row, key, value)

    def get_tool_call(self, call_id: str) -> dict[str, Any] | None:
        with self._session() as s:
            row = s.get(ToolCallRow, call_id)
            if row is None:
                return None
            return self._row_to_dict(
                row,
                (
                    "id",
                    "task_id",
                    "step",
                    "tool",
                    "args_digest",
                    "verdict",
                    "approval_id",
                    "status",
                    "error_kind",
                    "started_at",
                    "ended_at",
                    "result_digest",
                    "tokens",
                ),
            )

    def list_tool_calls(
        self, task_id: str | None = None, status: CallStatus | None = None
    ) -> list[dict[str, Any]]:
        with self._session() as s:
            stmt = select(ToolCallRow)
            if task_id is not None:
                stmt = stmt.where(ToolCallRow.task_id == task_id)
            if status is not None:
                stmt = stmt.where(ToolCallRow.status == status.value)
            rows = list(s.scalars(stmt).all())
        return [
            self._row_to_dict(
                r,
                ("id", "task_id", "step", "tool", "args_digest", "verdict", "status", "error_kind"),
            )
            for r in rows
        ]

    # -- approvals -----------------------------------------------------
    def create_approval(
        self,
        approval_id: str,
        *,
        tool_call_id: str,
        requester: str,
        args_digest: str,
    ) -> str:
        with self._session.begin() as s:
            s.add(
                ApprovalRow(
                    id=approval_id,
                    tool_call_id=tool_call_id,
                    status=ApprovalStatus.PENDING.value,
                    requester=requester,
                    approver=None,
                    decided_at=None,
                    reason=None,
                    args_digest=args_digest,
                )
            )
        return approval_id

    def resolve_approval(
        self,
        approval_id: str,
        status: ApprovalStatus,
        *,
        approver: str | None,
        reason: str | None = None,
        decided_at: datetime | None = None,
    ) -> None:
        with self._session.begin() as s:
            row = s.get(ApprovalRow, approval_id)
            if row is None:
                raise KeyError(f"approval not found: {approval_id}")
            if row.status != ApprovalStatus.PENDING.value:
                raise RuntimeError(f"approval {approval_id} already resolved: {row.status}")
            row.status = status.value
            row.approver = approver
            row.reason = reason
            row.decided_at = decided_at or self._clock.now()

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        with self._session() as s:
            row = s.get(ApprovalRow, approval_id)
            if row is None:
                return None
            return self._row_to_dict(
                row,
                ("id", "tool_call_id", "status", "requester", "approver", "decided_at", "reason", "args_digest"),
            )

    # -- idempotency ---------------------------------------------------
    def _envelope(self, row: IdempotencyRow) -> dict[str, Any]:
        return json.loads(row.result_json)

    def claim_idempotency(self, key: str, tool: str, args_digest: str) -> ClaimOutcome:
        now = self._clock.now()
        envelope = {
            "status": "claimed",
            "tool": tool,
            "args_digest": args_digest,
            "result": None,
            "result_digest": None,
            "updated_at": now.isoformat(),
        }
        with self._session() as s:
            existing = s.get(IdempotencyRow, key)
            if existing is not None:
                return self._classify(existing, tool, args_digest)
            s.add(
                IdempotencyRow(
                    key=key,
                    tool=tool,
                    args_digest=args_digest,
                    result_json=canonical_json(envelope),
                    created_at=now,
                )
            )
            try:
                s.commit()
            except IntegrityError:
                s.rollback()
                existing = s.get(IdempotencyRow, key)
                if existing is None:  # pragma: no cover - 并发极端情形
                    raise
                return self._classify(existing, tool, args_digest)
        return ClaimOutcome(status="claimed", envelope=envelope)

    def _classify(self, row: IdempotencyRow, tool: str, args_digest: str) -> ClaimOutcome:
        if row.tool != tool or row.args_digest != args_digest:
            return ClaimOutcome(
                status="conflict",
                existing_tool=row.tool,
                existing_args_digest=row.args_digest,
            )
        env = self._envelope(row)
        status = str(env.get("status"))
        if status == "committed":
            return ClaimOutcome(status="hit", envelope=env)
        return ClaimOutcome(status="inflight", envelope=env)

    def store_envelope(self, key: str, envelope: Mapping[str, Any]) -> None:
        with self._session.begin() as s:
            row = s.get(IdempotencyRow, key)
            if row is None:
                raise KeyError(f"idempotency key not claimed: {key}")
            row.result_json = canonical_json(dict(envelope))

    def get_envelope(self, key: str) -> dict[str, Any] | None:
        with self._session() as s:
            row = s.get(IdempotencyRow, key)
            return self._envelope(row) if row else None

    # -- audit index ---------------------------------------------------
    def append_audit_index(
        self,
        *,
        seq: int,
        task_id: str | None,
        kind: str,
        hash_: str,
        prev_hash: str,
    ) -> None:
        with self._session.begin() as s:
            s.add(
                AuditIndexRow(
                    seq=seq,
                    task_id=task_id,
                    kind=kind,
                    hash=hash_,
                    prev_hash=prev_hash,
                    created_at=self._clock.now(),
                )
            )

    def audit_index_count(self) -> int:
        with self._session() as s:
            rows = s.scalars(select(AuditIndexRow)).all()
            return len(rows)

    # -- journal -------------------------------------------------------
    def append_journal_row(self, task_id: str, step: int, phase: str, payload_digest: str) -> int:
        with self._session.begin() as s:
            row = JournalRow(
                task_id=task_id,
                step=step,
                phase=phase,
                payload_digest=payload_digest,
                created_at=self._clock.now(),
            )
            s.add(row)
            s.flush()
            journal_id = row.id
        return int(journal_id)

    def journal_rows(self, task_id: str) -> list[dict[str, Any]]:
        with self._session() as s:
            stmt = select(JournalRow).where(JournalRow.task_id == task_id).order_by(JournalRow.id)
            rows = list(s.scalars(stmt).all())
        return [
            self._row_to_dict(r, ("id", "task_id", "step", "phase", "payload_digest", "created_at"))
            for r in rows
        ]

    def count_side_effect_executions(self, task_id: str) -> int:
        """写入类调用中“已执行”的次数（用于重复副作用检测）。"""
        with self._session() as s:
            stmt = select(ToolCallRow).where(
                ToolCallRow.task_id == task_id,
                ToolCallRow.status.in_([CallStatus.EXECUTED.value, CallStatus.COMMITTED.value]),
            )
            rows = list(s.scalars(stmt).all())
        return sum(1 for r in rows if r.result_digest is not None)

    # -- dead letters（T21：人工接管凭据） -------------------------------
    _DL_FIELDS = (
        "id",
        "task_id",
        "step",
        "tool",
        "reason",
        "payload_digest",
        "status",
        "created_at",
        "updated_at",
    )

    def enqueue_dead_letter(
        self,
        *,
        task_id: str,
        step: int,
        tool: str,
        reason: str,
        payload_digest: str,
    ) -> str:
        """入队一条死信，返回 `dl-####`。status 初始为 `open`。"""
        dl_id = f"dl-{self.next_id('dl'):04d}"
        now = self._clock.now()
        with self._session.begin() as s:
            s.add(
                DeadLetterRow(
                    id=dl_id,
                    task_id=task_id,
                    step=int(step),
                    tool=str(tool),
                    reason=str(reason),
                    payload_digest=str(payload_digest),
                    status="open",
                    created_at=now,
                    updated_at=now,
                )
            )
        return dl_id

    def list_dead_letters(self, status: str | None = None) -> list[dict[str, Any]]:
        with self._session() as s:
            stmt = select(DeadLetterRow)
            if status is not None:
                stmt = stmt.where(DeadLetterRow.status == status)
            rows = list(s.scalars(stmt).all())
        return [self._row_to_dict(r, self._DL_FIELDS) for r in rows]

    def get_dead_letter(self, dl_id: str) -> dict[str, Any] | None:
        with self._session() as s:
            row = s.get(DeadLetterRow, dl_id)
            if row is None:
                return None
            return self._row_to_dict(row, self._DL_FIELDS)

    def resolve_dead_letter(self, dl_id: str, resolution: str) -> None:
        """把死信标为已解决；解决方式追加进 `reason`（不额外加列）。"""
        if not str(resolution).strip():
            raise ValueError("resolution must be non-empty")
        with self._session.begin() as s:
            row = s.get(DeadLetterRow, dl_id)
            if row is None:
                raise KeyError(f"dead letter not found: {dl_id}")
            if row.status == "resolved":
                raise ValueError(f"dead letter already resolved: {dl_id}")
            row.status = "resolved"
            row.reason = f"{row.reason} | resolution={resolution}"
            row.updated_at = self._clock.now()

    def dead_letter_count(self, status: str | None = None) -> int:
        with self._session() as s:
            stmt = select(DeadLetterRow)
            if status is not None:
                stmt = stmt.where(DeadLetterRow.status == status)
            return len(list(s.scalars(stmt).all()))


def side_effect_rank(side_effect: SideEffect) -> int:
    return {SideEffect.NONE: 0, SideEffect.WRITE: 1, SideEffect.EXTERNAL: 2}[side_effect]


class StoreIdGen:
    """持久化 ID 生成器（`IdGen` 协议的实现）：`<kind>-0001` 递增。

    序号来自 `StateStore.next_id()` 的原子分配，因此**跨进程、跨重启不回退**。
    与 `models.SeqIdGen`（进程内、仅供确定性单测注入）接口完全一致，可直接替换。
    """

    def __init__(self, store: StateStore) -> None:
        self._store = store

    def new(self, kind: str) -> str:
        return f"{kind}-{self._store.next_id(kind):04d}"
