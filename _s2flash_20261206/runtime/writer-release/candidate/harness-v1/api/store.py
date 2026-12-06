"""API 层自有持久化（不碰 `gov_harness.state` 的既有表）。

三张表，全部属"接口面记账"：
- `api_idempotency(scope, key, body_digest, resource_id, response_json, created_at)`
  —— POST /v1/tasks 等创建型接口的幂等信封；
- `api_tasks(task_id, scenario, autonomy, budget_json, session_id, trace_id, clearance, created_at)`
  —— 任务在 API 侧的元数据（M1 的 `tasks` 表只存 tenant/user/status）；
- `api_pending(approval_id, task_id, step, session_id, tool, args_json, subject_json,
   autonomy, required_role, call_id, status, created_at)`
  —— 202 待审批调用的完整参数（M1 的审批表只存 args_digest，无法在批准后重放参数）。

为什么不用 SQLAlchemy：本层只做 KV/短行记账，stdlib sqlite3 足够，且避免给 API 引入额外依赖。
"""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import contextmanager
import sqlite3
import time
from pathlib import Path
from typing import Any, Mapping

from api.errors import ApiError

S2_WRITER_QUEUE_SECONDS = 30.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS api_idempotency (
    scope TEXT NOT NULL,
    key TEXT NOT NULL,
    body_digest TEXT NOT NULL,
    resource_id TEXT,
    response_json TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (scope, key)
);
CREATE TABLE IF NOT EXISTS api_tasks (
    task_id TEXT PRIMARY KEY,
    scenario TEXT NOT NULL,
    autonomy TEXT NOT NULL,
    budget_json TEXT NOT NULL,
    session_id TEXT NOT NULL,
    trace_id TEXT NOT NULL,
    clearance TEXT NOT NULL,
    served_by TEXT,
    models_config TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS api_pending (
    approval_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    step INTEGER NOT NULL,
    session_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    args_json TEXT NOT NULL,
    subject_json TEXT NOT NULL,
    autonomy TEXT NOT NULL,
    required_role TEXT,
    call_id TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS api_pending_defers (
    approval_id TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    tool TEXT NOT NULL,
    args_digest TEXT,
    rule TEXT,
    required_role TEXT,
    session_id TEXT,
    call_id TEXT,
    subject_json TEXT NOT NULL,
    requester TEXT,
    status TEXT NOT NULL,
    approver TEXT,
    decided_at REAL,
    reason TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_api_pending_task ON api_pending(task_id, status);
CREATE INDEX IF NOT EXISTS idx_api_defers_status ON api_pending_defers(status, created_at);
"""

#: M6-c 追加的"服务模型"记账列（旧库升级时 ALTER TABLE 补上，避免重建库）
_TASK_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("served_by", "TEXT"),
    ("models_config", "TEXT"),
)


def _migrate_tasks_columns(conn: sqlite3.Connection) -> None:
    existing = {row[1] for row in conn.execute("PRAGMA table_info(api_tasks)")}
    for name, sql_type in _TASK_MIGRATIONS:
        if name not in existing:
            conn.execute(f"ALTER TABLE api_tasks ADD COLUMN {name} {sql_type}")


@contextmanager
def kernel_file_lock(path: Path, *, wait: bool, timeout: float | None = None):
    """Own a sidecar lock until the handle closes, including on process death."""
    deadline = None if timeout is None else time.monotonic() + timeout
    with path.open("a+b") as handle:
        while True:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait and deadline is None else fcntl.LOCK_NB))
            except (BlockingIOError, PermissionError) as exc:
                if os.name != "nt" and not isinstance(exc, BlockingIOError):
                    raise
                if not wait or (deadline is not None and time.monotonic() >= deadline):
                    yield False
                    return
                time.sleep(0.005)
            else:
                break
        yield True


class ApiStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(SCHEMA)
            _migrate_tasks_columns(conn)

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def close(self) -> None:  # 兼容 Runtime 风格；sqlite 连接是按需打开的
        return None

    # -- 幂等 ---------------------------------------------------------
    @contextmanager
    def serialize_notice_revision(self):
        """Reserve the API store while a notice revision is allocated and committed.

        The artifact gateway and revision ledger have separate stores. Holding this
        transaction orders concurrent writers across API processes without a new table.
        """
        # Wait for another cooperating S2 writer before entering SQLite's busy
        # window. The DB reservation still orders us against other API writers.
        lock = self.path.with_name(self.path.name + ".s2-write.lock")
        with kernel_file_lock(lock, wait=True, timeout=S2_WRITER_QUEUE_SECONDS) as owner:
            if not owner:
                raise ApiError("tool_timeout", "S2 写入队列等待超时，请稍后重试",
                               {"reason": "s2_writer_queue_timeout"})
            conn = self._conn()
            try:
                try:
                    conn.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    code = getattr(exc, "sqlite_errorcode", None)
                    if code is None or (code & 0xff) not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
                    raise ApiError("tool_timeout", "S2 写入数据库正在使用，请稍后重试",
                                   {"reason": "s2_writer_database_busy"}) from exc
                yield
            finally:
                conn.close()

    @contextmanager
    def creation_owner(self, scope: str, key: str):
        """A per-operation kernel lock dies with the worker. Never steal a long-running request."""
        directory = self.path.parent / "creation-locks"
        directory.mkdir(exist_ok=True)
        name = hashlib.sha256(json.dumps([scope, key]).encode()).hexdigest()
        with kernel_file_lock(directory / name, wait=False) as owner:
            yield owner

    def claim_s2_repair(self, task_id: str, digest: str) -> bool:
        with self._conn() as conn:
            row = conn.execute(
                "INSERT INTO api_idempotency(scope,key,body_digest,resource_id,response_json,created_at) "
                "VALUES('s2-directed-revision',?,?,?,'{}',?) ON CONFLICT(scope,key) DO NOTHING",
                (task_id, digest, task_id, time.time()),
            )
            return row.rowcount == 1

    def record_creation(self, scope: str, key: str, task_id: str | None, status: Mapping[str, Any]) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE api_idempotency SET resource_id=COALESCE(resource_id,?), response_json=? "
                "WHERE scope=? AND key=?",
                (task_id, json.dumps(status, ensure_ascii=False), scope, key),
            )

    def interrupted_creation(self, task_id: str):
        with self._conn() as conn:
            row = conn.execute(
                "SELECT response_json FROM api_idempotency WHERE resource_id=? "
                "AND scope LIKE 'scenario_tasks:%' LIMIT 1", (task_id,)
            ).fetchone()
        if row:
            payload = json.loads(row[0]).get("payload") or {}
            if payload.get("generation_status") == "interrupted":
                return {"revision": payload["revision"], "code": payload["generation_error"]["code"]}
        return None

    def idempotency_get(self, scope: str, key: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM api_idempotency WHERE scope=? AND key=?", (scope, key)
            ).fetchone()
        return dict(row) if row else None

    def idempotency_put(
        self,
        scope: str,
        key: str,
        body_digest: str,
        resource_id: str | None,
        response: Mapping[str, Any],
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO api_idempotency(scope,key,body_digest,resource_id,response_json,created_at)"
                " VALUES(?,?,?,?,?,?)",
                (
                    scope,
                    key,
                    body_digest,
                    resource_id,
                    json.dumps(response, ensure_ascii=False, sort_keys=True),
                    time.time(),
                ),
            )

    # -- 任务元数据 ---------------------------------------------------
    def task_meta_put(
        self,
        task_id: str,
        *,
        scenario: str,
        autonomy: str,
        budget: Mapping[str, Any],
        session_id: str,
        trace_id: str,
        clearance: str,
        served_by: str | None = None,
        models_config: str | None = None,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO api_tasks(task_id,scenario,autonomy,budget_json,session_id,trace_id,"
                "clearance,served_by,models_config,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    task_id,
                    scenario,
                    autonomy,
                    json.dumps(budget, ensure_ascii=False, sort_keys=True),
                    session_id,
                    trace_id,
                    clearance,
                    served_by,
                    models_config,
                    time.time(),
                ),
            )

    def task_meta_get(self, task_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM api_tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["budget"] = json.loads(data.pop("budget_json"))
        return data

    # -- 待审批调用 ---------------------------------------------------
    def pending_put(
        self,
        approval_id: str,
        *,
        task_id: str,
        step: int,
        session_id: str,
        tool: str,
        args: Mapping[str, Any],
        subject: Mapping[str, Any],
        autonomy: str,
        required_role: str | None,
        call_id: str,
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO api_pending(approval_id,task_id,step,session_id,tool,args_json,subject_json,"
                "autonomy,required_role,call_id,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    approval_id,
                    task_id,
                    step,
                    session_id,
                    tool,
                    json.dumps(args, ensure_ascii=False, sort_keys=True),
                    json.dumps(subject, ensure_ascii=False, sort_keys=True),
                    autonomy,
                    required_role,
                    call_id,
                    "pending",
                    time.time(),
                ),
            )

    def pending_get(self, approval_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM api_pending WHERE approval_id=?", (approval_id,)
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["args"] = json.loads(data.pop("args_json"))
        data["subject"] = json.loads(data.pop("subject_json"))
        return data

    def pending_update_status(self, approval_id: str, status: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE api_pending SET status=? WHERE approval_id=?", (status, approval_id)
            )

    def pending_for_task(self, task_id: str, status: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM api_pending WHERE task_id=?"
        args: list[Any] = [task_id]
        if status is not None:
            sql += " AND status=?"
            args.append(status)
        with self._conn() as conn:
            rows = conn.execute(sql + " ORDER BY created_at", args).fetchall()
        return [dict(r) for r in rows]

    # -- 人工裁决通道（E193：L2 require_approval 挂起单） -------------------
    def defer_put(
        self,
        approval_id: str,
        *,
        tool: str,
        subject: Mapping[str, Any],
        args_digest: str | None = None,
        rule: str | None = None,
        required_role: str | None = None,
        session_id: str | None = None,
        call_id: str | None = None,
        requester: str | None = None,
        channel: str = "l2_deferred",
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO api_pending_defers(approval_id,channel,tool,args_digest,rule,"
                "required_role,session_id,call_id,subject_json,requester,status,approver,"
                "decided_at,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    approval_id,
                    channel,
                    tool,
                    args_digest,
                    rule,
                    required_role,
                    session_id,
                    call_id,
                    json.dumps(subject, ensure_ascii=False, sort_keys=True),
                    requester,
                    "pending",
                    None,
                    None,
                    None,
                    time.time(),
                ),
            )

    def defer_get(self, approval_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM api_pending_defers WHERE approval_id=?", (approval_id,)
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["subject"] = json.loads(data.pop("subject_json") or "{}")
        return data

    def defer_decide(
        self,
        approval_id: str,
        *,
        status: str,
        approver: str,
        reason: str | None = None,
    ) -> bool:
        """CAS：只有 `pending` 能被改成 approved/rejected/expired；返回是否真的更新。"""
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE api_pending_defers SET status=?,approver=?,reason=?,decided_at=?"
                " WHERE approval_id=? AND status='pending'",
                (status, approver, reason, time.time(), approval_id),
            )
            return cur.rowcount == 1

    def defer_list(
        self, *, status: str = "pending", limit: int = 50, offset: int = 0
    ) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT approval_id,channel,tool,args_digest,rule,required_role,session_id,"
                "call_id,subject_json,requester,status,approver,decided_at,reason,created_at"
                " FROM api_pending_defers WHERE status=? ORDER BY created_at, approval_id"
                " LIMIT ? OFFSET ?",
                (status, int(limit), int(offset)),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for raw in rows:
            item = dict(raw)
            item["subject"] = json.loads(item.pop("subject_json") or "{}")
            items.append(item)
        return items

    # -- 审批队列（M6-b） ---------------------------------------------
    def list_pending(
        self, *, status: str = "pending", limit: int = 20, offset: int = 0
    ) -> list[dict[str, Any]]:
        """按状态分页列出 `api_pending`（不含完整参数，队列接口不需要）。"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT approval_id,task_id,step,session_id,tool,required_role,status,created_at"
                " FROM api_pending WHERE status=? ORDER BY created_at, approval_id LIMIT ? OFFSET ?",
                (status, int(limit), int(offset)),
            ).fetchall()
        return [dict(r) for r in rows]
