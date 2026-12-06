"""审计（G 子系统）：追加式 JSONL + SHA-256 哈希链 + SQLite 索引。

M1 只做哈希链（可检出篡改与断点），不做 HMAC/签名——签名与密钥管理属 M2+
（`I` 子系统：cosign + 元数据固定）。链路以 JSONL 为准，`audit_index` 仅镜像。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from .models import (
    AUDIT_REQUIRED_FIELDS,
    AuditEvent,
    AuditKind,
    Clock,
    audit_hash,
)
from .state import StateStore


class AuditChainError(RuntimeError):
    """审计链损坏（断点或哈希不一致）。"""


class AuditLog:
    def __init__(self, path: str | Path, clock: Clock, store: StateStore | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        self._store = store
        self._seq = 0
        self._last_hash = ""
        if self.path.is_file():
            self._reload()

    # -- 重启连续性 ----------------------------------------------------
    def _reload(self) -> None:
        ok, broken = self.verify_chain()
        if not ok:
            raise AuditChainError(f"existing audit chain broken at seq={broken}")
        lines = [line for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]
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

    # -- 追加 ----------------------------------------------------------
    def append(
        self,
        kind: AuditKind,
        *,
        task_id: str | None = None,
        tool: str | None = None,
        **fields: Any,
    ) -> AuditEvent:
        self._check_required(kind, task_id, tool, fields)
        seq = self._seq + 1
        prev_hash = self._last_hash
        body = {
            "seq": seq,
            "ts": self._clock.now().isoformat(),
            "kind": kind.value,
            "task_id": task_id,
            "tool": tool,
            "fields": dict(fields),
            "prev_hash": prev_hash,
        }
        new_hash = audit_hash(prev_hash, body)
        event = AuditEvent(
            seq=seq,
            ts=body["ts"],
            kind=kind,
            task_id=task_id,
            tool=tool,
            fields=dict(fields),
            prev_hash=prev_hash,
            hash=new_hash,
        )
        line = json.dumps(event.to_dict(), ensure_ascii=False, sort_keys=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
            fh.flush()
        self._seq = seq
        self._last_hash = new_hash
        if self._store is not None:
            self._store.append_audit_index(
                seq=seq, task_id=task_id, kind=kind.value, hash_=new_hash, prev_hash=prev_hash
            )
        return event

    @staticmethod
    def _check_required(
        kind: AuditKind, task_id: str | None, tool: str | None, fields: Mapping[str, Any]
    ) -> None:
        required = AUDIT_REQUIRED_FIELDS[kind]
        available = set(fields) | {"seq", "ts", "task_id", "tool"}
        missing = [name for name in required if name not in available]
        if missing:
            raise ValueError(f"audit {kind.value} missing required fields: {missing}")

    # -- 校验 ----------------------------------------------------------
    def verify_chain(self) -> tuple[bool, int | None]:
        """返回 (ok, first_broken_seq)。空链视为合法。"""
        if not self.path.is_file():
            return True, None
        prev_hash = ""
        expected_seq = 1
        for line_no, raw in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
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

    # -- 外部层摄入（M2：DSH pre-execute 插件 / 网关外写的 NDJSON） ------------
    def import_external(
        self,
        path: str | Path,
        *,
        exec_layer: str = "pre_execute",
        source_tag: str | None = None,
    ) -> int:
        """把外部层（如 DSH `tools/pre-execute` 插件）的 NDJSON 摄入同一条哈希链。

        约定与语义：
        - 输入每行一个对象，必须含 `tool`、`verdict`；`event=plugin-mounted` 之类非判定行跳过；
        - `verdict=allow`        → `decision.made`
        - `verdict=deny`，或被 L1 强制执行拒绝（`enforcement=deny`，如 `require_approval`
          在 L2 未接入时按 deny 执行）→ `decision.made` + `tool.failed`（error_kind 取 `code`）
        - `verdict=require_approval` → `decision.made`（L2 未接入时插件按 deny 执行，
          但审计保留策略原判，便于区分"策略要求审批"与"策略拒绝"）
        - **幂等**：同一源文件（按内容 sha256）重复导入返回 0，不重复追加；
        - **不留半截**：任一行非法即抛错，已摄入部分保留（审计链仍自洽，可重试）；
        - `exec_layer` 记入事件的 `fields`，用于区分 gateway / pre_execute / approval。
        """
        src = Path(path)
        if not src.is_file():
            raise ValueError(f"import source not found: {src}")
        raw = src.read_bytes()
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        marker = self.path.with_name(self.path.name + ".imports.json")
        imported: dict[str, int] = {}
        if marker.is_file():
            try:
                imported = json.loads(marker.read_text(encoding="utf-8"))
            except json.JSONDecodeError:  # pragma: no cover - 损坏的标记按空处理
                imported = {}
        if digest in imported:
            return 0

        count = 0
        for line_no, line in enumerate(raw.decode("utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"import line {line_no}: invalid JSON: {exc}") from exc
            if not isinstance(rec, dict):
                raise ValueError(f"import line {line_no}: not an object")
            if rec.get("event"):
                continue  # 插件生命周期事件不是判定
            verdict = rec.get("verdict")
            if verdict not in {"allow", "deny", "require_approval"}:
                raise ValueError(f"import line {line_no}: invalid verdict {verdict!r}")
            tool = str(rec.get("tool") or "")
            task_id = rec.get("task_id") or rec.get("session_id") or None
            call_id = str(rec.get("call_id") or rec.get("tool_call_id") or f"pre:{line_no}")
            reason = str(rec.get("reason") or "")
            rule = str(rec.get("rule") or "default")
            code = str(rec.get("code") or ("POLICY_DENIED" if verdict == "deny" else "n/a"))
            fingerprint = str(rec.get("policy_fingerprint") or "unknown")
            common = {"exec_layer": exec_layer, "args_digest": rec.get("args_digest")}
            if source_tag:
                common["source"] = source_tag
            self.append(
                AuditKind.DECISION_MADE,
                task_id=task_id,
                tool=tool,
                verdict=verdict,
                reason=reason,
                matched_rule=rule,
                policy_fingerprint=fingerprint,
                **common,
            )
            count += 1
            if verdict == "deny" or str(rec.get("enforcement") or "") == "deny":
                self.append(
                    AuditKind.TOOL_FAILED,
                    task_id=task_id,
                    tool=tool,
                    tool_call_id=call_id,
                    error_kind=code,
                    retryable=False,
                    attempt=1,
                    **common,
                )
                count += 1

        imported[digest] = count
        marker.write_text(json.dumps(imported, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        return count

    # -- 查询与导出 ----------------------------------------------------
    def events(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        out: list[dict[str, Any]] = []
        for raw in self.path.read_text(encoding="utf-8").splitlines():
            if raw.strip():
                out.append(json.loads(raw))
        return out

    def query(
        self,
        *,
        task_id: str | None = None,
        kind: AuditKind | None = None,
        tool: str | None = None,
    ) -> list[dict[str, Any]]:
        out = []
        for event in self.events():
            if task_id is not None and event.get("task_id") != task_id:
                continue
            if kind is not None and event.get("kind") != kind.value:
                continue
            if tool is not None and event.get("tool") != tool:
                continue
            out.append(event)
        return out

    def kinds(self, task_id: str | None = None) -> list[str]:
        return [event["kind"] for event in self.query(task_id=task_id)]

    def export(self, path: str | Path, fmt: str = "jsonl") -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        events = self.events()
        if fmt == "jsonl":
            text = "".join(
                json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in events
            )
        elif fmt == "json":
            text = json.dumps(events, ensure_ascii=False, indent=2, sort_keys=True)
        else:
            raise ValueError(f"unsupported export format: {fmt}")
        target.write_text(text, encoding="utf-8")
        return target


def append_many(audit: AuditLog, items: Iterable[tuple[AuditKind, Mapping[str, Any]]]) -> list[AuditEvent]:
    """批量追加（测试与迁移辅助），保持顺序。"""
    out = []
    for kind, fields in items:
        payload = dict(fields)
        task_id = payload.pop("task_id", None)
        tool = payload.pop("tool", None)
        out.append(audit.append(kind, task_id=task_id, tool=tool, **payload))
    return out
