"""耐久执行（K 子系统）：JournalStore 端口 + SQLite/NDJSON 实现。

裁决 D3：M1 只实现 SQLite journal；DBOS/Temporal 的对比实验（T-10）未跑，
因此**不引入任何编排框架**，只把端口与语义定死：

- `begin`：进入一步（payload 落 NDJSON，DB 只存 digest）——**执行副作用之前**
- `commit`：该步提交点（verify 通过之后）
- 重放：`plan(task_id)` 给出 committed / pending；pending 的步按幂等键“先核对再执行”
  （见 `gateway.resume`），保证副作用恰好一次。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

from .models import Clock, JournalPhase, canonical_json, content_digest
from .state import StateStore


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

    # -- 内部 ----------------------------------------------------------
    def _read_lines(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        out: list[dict[str, Any]] = []
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            if raw.strip():
                out.append(json.loads(raw))
        return out

    def _next_id(self) -> int:
        lines = self._read_lines()
        return (max(int(line["id"]) for line in lines) + 1) if lines else 1

    # -- 写 ------------------------------------------------------------
    def record(self, task_id: str, step: int, phase: JournalPhase, payload: Mapping[str, Any]) -> JournalEntry:
        if not isinstance(phase, JournalPhase):
            raise JournalError(f"phase must be JournalPhase, got {phase!r}")
        entry_id = self._next_id()
        digest = content_digest(dict(payload))
        record = {
            "id": entry_id,
            "task_id": task_id,
            "step": int(step),
            "phase": phase.value,
            "payload": dict(payload),
            "digest": digest,
            "created_at": self._clock.now().isoformat(),
        }
        # 先落 payload（崩溃也不会丢），再写 DB 的 digest 镜像
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
        db_id = self._store.append_journal_row(task_id, int(step), phase.value, digest)
        if db_id != entry_id:
            raise JournalError(
                f"journal id mismatch (file={entry_id}, db={db_id}); 多写者会破坏重放顺序"
            )
        return JournalEntry(
            id=entry_id,
            task_id=task_id,
            step=int(step),
            phase=phase,
            payload=dict(payload),
            digest=digest,
            created_at=record["created_at"],
        )

    # -- 读 ------------------------------------------------------------
    def entries(self, task_id: str) -> list[JournalEntry]:
        out: list[JournalEntry] = []
        for line in self._read_lines():
            if line.get("task_id") != task_id:
                continue
            out.append(
                JournalEntry(
                    id=int(line["id"]),
                    task_id=str(line["task_id"]),
                    step=int(line["step"]),
                    phase=JournalPhase(line["phase"]),
                    payload=dict(line.get("payload") or {}),
                    digest=str(line["digest"]),
                    created_at=str(line["created_at"]),
                )
            )
        out.sort(key=lambda e: e.id)
        return out

    def plan(self, task_id: str) -> ReplayPlan:
        entries = self.entries(task_id)
        begun: dict[str, JournalEntry] = {}
        committed: set[str] = set()
        for entry in entries:
            unit = _unit_key(entry)
            if entry.phase is JournalPhase.BEGIN:
                begun.setdefault(unit, entry)
            elif entry.phase is JournalPhase.COMMIT:
                committed.add(unit)
        pending_units = [unit for unit in begun if unit not in committed]
        pending_units.sort(key=lambda unit: begun[unit].id)
        pending_entries = tuple(begun[unit] for unit in pending_units)
        return ReplayPlan(
            task_id=task_id,
            committed_steps=tuple(sorted({e.step for u, e in begun.items() if u in committed})),
            pending_steps=tuple(sorted({begun[u].step for u in pending_units})),
            pending_entries=pending_entries,
        )

    def payload_for_step(self, task_id: str, step: int) -> dict[str, Any] | None:
        for entry in self.entries(task_id):
            if entry.step == step and entry.phase is JournalPhase.BEGIN:
                return dict(entry.payload)
        return None


def iter_phases(entries: Iterable[JournalEntry]) -> list[tuple[int, str]]:
    return [(e.step, e.phase.value) for e in entries]


def _unit_key(entry: JournalEntry) -> str:
    """提交/重放的最小单位：一次工具调用（用 call_id 对齐），退化到 step。"""
    call_id = entry.payload.get("call_id")
    return str(call_id) if call_id else f"step:{entry.step}"
