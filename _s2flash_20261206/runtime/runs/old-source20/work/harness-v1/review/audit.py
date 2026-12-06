"""人审审计链（C2）：独立 JSONL + SHA-256 哈希链。

为什么是独立链：`gov_harness.models.AuditKind` 是 `src` 里的闭集枚举，
本项目硬约束"不改 src"，因此无法把 `review.decided` 等事件追加进既有审计链。
本模块复用 `gov_harness.models.audit_hash` 的**同一算法与同一记录格式**，
单独写 `review_audit.jsonl`；evidence 里与既有链合并展示，但两条链分别 `verify_chain`。

记录格式（与 gov 链逐字段同构）：

    {"seq": 1, "ts": "...", "kind": "review.decided", "task_id": "task-0001",
     "tool": "review", "fields": {...}, "prev_hash": "", "hash": "sha256:..."}
"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from gov_harness.models import Clock, audit_hash

#: 人审链允许的事件类型（固定；service 只发这些）
REVIEW_KINDS = frozenset(
    {
        "review.submitted",
        "review.resubmitted",
        "review.decided",
        "review.denied_self_review",
        "review.conflict",
        "review.expired",
        "review.gate_blocked",
        "review.invalid_transition",
        "revision.created",
        "revision.restored",
        "task.finalized",
        # D2：未批准就尝试定稿（越权尝试留痕，状态机行为不变）
        "finalize.denied",
    }
)


class ReviewAuditError(RuntimeError):
    """人审审计链损坏（断点或哈希不一致）。"""


class ReviewAudit:
    def __init__(self, path: str | Path, clock: Clock) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._lock = threading.RLock()
        self._seq = 0
        self._last_hash = ""
        if self.path.is_file() and self.path.stat().st_size:
            self._reload()

    def _reload(self) -> None:
        ok, broken = self.verify_chain()
        if not ok:
            raise ReviewAuditError(f"existing review audit chain broken at seq={broken}")
        lines = [
            line
            for line in self.path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if lines:
            last = json.loads(lines[-1])
            self._seq = int(last["seq"])
            self._last_hash = str(last["hash"])

    @property
    def seq(self) -> int:
        return self._seq

    @property
    def last_hash(self) -> str:
        return self._last_hash

    def append(
        self,
        kind: str,
        *,
        task_id: str | None = None,
        tool: str = "review",
        **fields: Any,
    ) -> dict[str, Any]:
        if kind not in REVIEW_KINDS:
            raise ValueError(f"unknown review audit kind: {kind!r}")
        with self._lock:
            seq = self._seq + 1
            prev_hash = self._last_hash
            body = {
                "seq": seq,
                "ts": self._clock.now().isoformat(),
                "kind": kind,
                "task_id": task_id,
                "tool": tool,
                "fields": dict(fields),
                "prev_hash": prev_hash,
            }
            new_hash = audit_hash(prev_hash, body)
            record = {**body, "hash": new_hash}
            line = json.dumps(record, ensure_ascii=False, sort_keys=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
                fh.flush()
            self._seq = seq
            self._last_hash = new_hash
            return record

    def verify_chain(self) -> tuple[bool, int | None]:
        """返回 `(ok, first_broken_seq)`；空文件视为合法。"""
        if not self.path.is_file() or self.path.stat().st_size == 0:
            return True, None
        prev_hash = ""
        expected_seq = 1
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            try:
                record = json.loads(raw)
            except json.JSONDecodeError:
                return False, expected_seq
            seq = record.get("seq")
            if seq != expected_seq:
                return False, int(seq) if isinstance(seq, int) else expected_seq
            if record.get("prev_hash") != prev_hash:
                return False, seq
            body = {k: v for k, v in record.items() if k != "hash"}
            if audit_hash(prev_hash, body) != record.get("hash"):
                return False, seq
            prev_hash = str(record.get("hash"))
            expected_seq += 1
        return True, None

    def events(self, task_id: str | None = None) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        out: list[dict[str, Any]] = []
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            record = json.loads(raw)
            if task_id is not None and record.get("task_id") != task_id:
                continue
            out.append(record)
        return out

    def kinds(self, task_id: str | None = None) -> list[str]:
        return [e["kind"] for e in self.events(task_id=task_id)]

    def export(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = "".join(
            json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n"
            for e in self.events()
        )
        target.write_text(text, encoding="utf-8")
        return target


__all__ = ["REVIEW_KINDS", "ReviewAudit", "ReviewAuditError"]
