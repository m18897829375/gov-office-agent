"""耐久执行（K 子系统）：JournalStore 端口 + SQLite/NDJSON 实现。

裁决 D3：M1 只实现 SQLite journal；DBOS/Temporal 的对比实验（T-10）未跑，
因此**不引入任何编排框架**，只把端口与语义定死：

- `begin`：进入一步（SQLite 持久化完整事件，再排空到 NDJSON）——**执行副作用之前**
- `commit`：该步提交点（verify 通过之后）
- 重放：`plan(task_id)` 给出 committed / pending；pending 的步按幂等键“先核对再执行”
  （见 `gateway.resume`），保证副作用恰好一次。
"""

from __future__ import annotations

import json
import os
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from .models import Clock, JournalPhase, canonical_json, content_digest
from sqlalchemy import select
from sqlalchemy.engine import Connection

from .state import JournalEventRow, JournalProjectionRow, JournalRow, StateStore


class JournalError(RuntimeError):
    pass


@dataclass(frozen=True)
class JournalEntry:
    id: int
    task_id: str
    step: int
    phase: JournalPhase
    payload: Mapping[str, Any]
    digest: str
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "step": self.step,
            "phase": self.phase.value,
            "payload": dict(self.payload),
            "digest": self.digest,
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class ReplayPlan:
    task_id: str
    committed_steps: tuple[int, ...]
    pending_steps: tuple[int, ...]
    pending_entries: tuple[JournalEntry, ...]

    @property
    def has_pending(self) -> bool:
        return bool(self.pending_entries)

    @property
    def commit_point(self) -> int:
        return max(self.committed_steps) if self.committed_steps else -1


class JournalStore:
    """端口：未来 `DurableExecutionJournal(DBOS)` 实现同一签名即可替换。"""

    def record(self, task_id: str, step: int, phase: JournalPhase, payload: Mapping[str, Any]) -> JournalEntry:
        raise NotImplementedError

    def entries(self, task_id: str) -> list[JournalEntry]:
        raise NotImplementedError

    def plan(self, task_id: str) -> ReplayPlan:
        raise NotImplementedError


class SqliteJournalStore(JournalStore):
    def __init__(self, store: StateStore, payload_path: str | Path, clock: Clock) -> None:
        self._store = store
        self.path = Path(payload_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock

        self.drain()

    @staticmethod
    def _entry(event: dict[str, Any]) -> JournalEntry:
        return JournalEntry(**{**event, "phase": JournalPhase(event["phase"])})

    def record(self, task_id: str, step: int, phase: JournalPhase, payload: Mapping[str, Any]) -> JournalEntry:
        if not isinstance(phase, JournalPhase):
            raise JournalError(f"phase must be JournalPhase, got {phase!r}")
        payload = json.loads(canonical_json(dict(payload)))
        digest = content_digest(payload)
        call_id = payload.get("call_id") or None
        events = JournalEventRow.__table__
        with self._store.engine.begin() as conn:
            conn.exec_driver_sql("BEGIN IMMEDIATE")
            existing = None
            if call_id is not None:
                existing = conn.scalar(select(events.c.line).where(
                    events.c.task_id == task_id, events.c.call_id == str(call_id),
                    events.c.phase == phase.value,
                ))
            if existing is not None:
                event = json.loads(existing)
                if event["step"] != int(step) or event["digest"] != digest:
                    raise JournalError(
                        f"journal identity conflict task={task_id} call={call_id} phase={phase.value} "
                        f"id={event['id']} previous={event['digest']} incoming={digest}"
                    )
            else:
                now = self._clock.now()
                result = conn.execute(JournalRow.__table__.insert().values(
                    task_id=task_id, step=int(step), phase=phase.value,
                    payload_digest=digest, created_at=now,
                ))
                event = dict(id=result.inserted_primary_key[0], task_id=task_id,
                             step=int(step), phase=phase.value, payload=payload,
                             digest=digest, created_at=now.isoformat())
                self._save_event(conn, event)
        self.drain()
        return self._entry(event)

    @staticmethod
    def _save_event(conn: Connection, event: dict[str, Any], *, original_line: str | None = None) -> None:
        call_id = event["payload"].get("call_id")
        events = JournalEventRow.__table__
        if original_line is not None and call_id:
            # Old writers emitted an additional BEGIN on retries. Preserve both receipts;
            # only the first owns the identity used for future retries.
            previous = conn.scalar(select(events.c.line).where(
                events.c.task_id == event["task_id"], events.c.call_id == str(call_id),
                events.c.phase == event["phase"],
            ))
            if previous is not None:
                first = json.loads(previous)
                if (first["step"], first["digest"]) != (event["step"], event["digest"]):
                    raise JournalError(
                        f"conflicting legacy call={call_id} phase={event['phase']} "
                        f"DB ids={first['id']},{event['id']}"
                    )
                call_id = None
        conn.execute(events.insert().values(
            id=event["id"], task_id=event["task_id"], phase=event["phase"],
            call_id=str(call_id) if call_id else None, line=original_line or canonical_json(event),
        ))

    @staticmethod
    def _signature(fh) -> str:
        stat = os.fstat(fh.fileno())
        return f"{stat.st_dev}:{stat.st_ino}:{stat.st_size}:{stat.st_mtime_ns}"

    def drain(self) -> None:
        # SQL writer lock also serializes projection across processes. Bound normal
        # batches so catching up after an outage yields to other SQLite writers.
        while True:
            with self._store.engine.begin() as conn:
                conn.exec_driver_sql("BEGIN IMMEDIATE")
                with self.path.open("a+b") as fh:
                    more = self._project_batch(conn, fh)
            if not more:
                return

    @staticmethod
    def _encoded_line(line: str) -> bytes:
        return (line if line.endswith("\n") else line + "\n").encode("utf-8")

    def _project_batch(self, conn: Connection, fh) -> bool:
        journal = JournalRow.__table__
        events = JournalEventRow.__table__
        projection = JournalProjectionRow.__table__
        marker = conn.execute(select(projection)).mappings().first()
        unchanged = marker is not None and marker["signature"] == self._signature(fh)
        last_id = marker["last_id"] if unchanged else 0
        if unchanged:
            fh.seek(0, os.SEEK_END)
        else:
            fh.seek(0)
        query = (select(journal.c.id, journal.c.task_id, journal.c.step, journal.c.phase,
                        journal.c.payload_digest, events.c.line)
                 .outerjoin(events, journal.c.id == events.c.id)
                 .where(journal.c.id > last_id).order_by(journal.c.id))
        if unchanged:
            query = query.limit(64)
        written = 0
        processed = 0
        for row in conn.execute(query).mappings():
            raw = fh.readline()
            line = row["line"]
            if raw.endswith(b"\n"):
                self._verify_line(conn, raw, row)
            else:
                if line is None:
                    raise JournalError(f"{self.path}: missing legacy payload for DB id={row['id']}")
                expected = self._encoded_line(line)
                if not expected.startswith(raw):
                    raise JournalError(f"{self.path}: divergent partial line for DB id={row['id']}")
                fh.write(expected[len(raw):])
                written += 1
            last_id = row["id"]
            processed += 1
            if written == 64:
                break
        # Bytes beyond the DB tail have no authoritative match. Preserve them.
        if written < 64 and not (unchanged and processed == 64) and fh.read(1):
            raise JournalError(f"{self.path}: file ahead of SQLite after id={last_id}")
        if written or not unchanged:
            fh.flush()
            os.fsync(fh.fileno())
            conn.execute(projection.delete().where(projection.c.id == 1))
            conn.execute(projection.insert().values(
                id=1, last_id=last_id, signature=self._signature(fh),
            ))
        return written == 64 or (unchanged and processed == 64)

    def _verify_line(self, conn: Connection, raw: bytes, row: Mapping[str, Any]) -> None:
        try:
            event = json.loads(raw)
            metadata = (event["id"], event["task_id"], event["step"], event["phase"], event["digest"])
            if metadata != (row["id"], row["task_id"], row["step"], row["phase"], row["payload_digest"]):
                raise ValueError("metadata differs from SQLite")
            if not isinstance(event["payload"], dict) or content_digest(event["payload"]) != event["digest"]:
                raise ValueError("payload digest mismatch")
            datetime.fromisoformat(event["created_at"])
            self._entry(event)
            if row["line"] is not None and raw != self._encoded_line(row["line"]):
                raise ValueError("full event differs from SQLite")
        except (KeyError, TypeError, ValueError) as exc:
            raise JournalError(f"{self.path}: invalid journal evidence for DB id={row['id']}: {exc}") from exc
        if row["line"] is None:
            self._save_event(conn, event, original_line=raw.decode("utf-8"))

    def entries(self, task_id: str) -> list[JournalEntry]:
        events = JournalEventRow.__table__
        with self._store.engine.connect() as conn:
            lines = conn.scalars(select(events.c.line).where(
                events.c.task_id == task_id).order_by(events.c.id))
            return [self._entry(json.loads(line)) for line in lines]

    def plan(self, task_id: str) -> ReplayPlan:
        entries = self.entries(task_id)
        pending: dict[int, JournalEntry] = {}
        calls: dict[str, int] = {}
        seen: set[str] = set()
        anonymous: dict[int, deque[int]] = defaultdict(deque)
        committed_steps: set[int] = set()
        for entry in entries:
            call_id = entry.payload.get("call_id")
            if entry.phase is JournalPhase.BEGIN:
                if call_id:
                    if str(call_id) in seen:
                        continue
                    seen.add(str(call_id))
                pending[entry.id] = entry
                if call_id:
                    calls[str(call_id)] = entry.id
                else:
                    anonymous[entry.step].append(entry.id)
            elif entry.phase is JournalPhase.COMMIT:
                if call_id:
                    begin_id = calls.pop(str(call_id), None)
                else:
                    queue = anonymous[entry.step]
                    begin_id = queue.popleft() if queue else None
                if begin_id is not None:
                    committed_steps.add(pending.pop(begin_id).step)
        return ReplayPlan(
            task_id=task_id, committed_steps=tuple(sorted(committed_steps)),
            pending_steps=tuple(sorted({entry.step for entry in pending.values()})),
            pending_entries=tuple(pending.values()),
        )

    def payload_for_step(self, task_id: str, step: int) -> dict[str, Any] | None:
        for entry in self.entries(task_id):
            if entry.step == step and entry.phase is JournalPhase.BEGIN:
                return dict(entry.payload)
        return None


def iter_phases(entries: Iterable[JournalEntry]) -> list[tuple[int, str]]:
    return [(e.step, e.phase.value) for e in entries]
