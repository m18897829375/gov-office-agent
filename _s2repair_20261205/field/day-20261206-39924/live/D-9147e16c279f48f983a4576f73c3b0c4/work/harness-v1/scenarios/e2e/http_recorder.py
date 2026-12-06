"""HTTP 记录中间件（D1）：每个请求一行 `http.ndjson`，供 `obs/ingest.py` 生成 http span。

只做"旁路记录"，不改变请求/响应语义：

- 时间戳用 `time.time_ns()`（epoch ns），与审计/轨迹的时间轴同源；
- `status` 取响应状态码；
- `request_id` 取响应头 `X-Request-Id`（`api/app.py` 的中间件会写），取不到则本地生成；
- `task_hint` 逐级提取：响应体 JSON 的 `task_id` / `id`（NDJSON 取首行）→
  query string 的 `task_id` / `id`（`/v1/audit/export?task_id=…` 的任务在查询串里）→
  路径 `/v1/scenarios/tasks/{id}` 或 `/v1/tasks/{id}/…` → null（真的取不到才 null）。

记录的请求数只用于回显（`count`），不进 `summary.json` 的键集合——D1 的硬要求是
mock/real 两种引擎的行为与证据键集合完全不变，只多一条 `http.ndjson`。
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

#: 路径里出现的任务 id（`/v1/scenarios/tasks/task-0001`、`/v1/tasks/task-0001/...`）
TASK_IN_PATH = re.compile(r"/(?:scenarios/)?tasks/([A-Za-z0-9._-]+)")

#: 响应体最多缓存这么多字节用于提取 task_hint（SSE 快照也够用）
MAX_BODY_BYTES = 262_144


class HttpRecorder:
    """ASGI 中间件：`await recorder(scope, receive, send)`。"""

    def __init__(self, app: Any, path: str | Path) -> None:
        self.app = app
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.count = 0
        self._lock = threading.Lock()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        started_ns = time.time_ns()
        method = str(scope.get("method") or "?")
        path = str(scope.get("path") or "?")
        state: dict[str, Any] = {"status": 0, "headers": {}, "body": b"", "error": None}

        async def send_wrapper(message: Any) -> None:
            if message.get("type") == "http.response.start":
                state["status"] = int(message.get("status") or 0)
                headers = {}
                for key, value in message.get("headers") or []:
                    headers[key.decode("latin-1").lower()] = value.decode("latin-1")
                state["headers"] = headers
            elif message.get("type") == "http.response.body":
                body = message.get("body") or b""
                if body and len(state["body"]) < MAX_BODY_BYTES:
                    room = MAX_BODY_BYTES - len(state["body"])
                    state["body"] = state["body"] + bytes(body[:room])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except BaseException as exc:  # noqa: BLE001 - 记录失败现场后原样抛出
            state["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            ended_ns = time.time_ns()
            status = int(state["status"] or 500)
            self._write(
                {
                    "started_ns": started_ns,
                    "ended_ns": ended_ns,
                    "method": method,
                    "path": path,
                    "status": status,
                    "request_id": state["headers"].get("x-request-id")
                    or f"req-{uuid.uuid4().hex[:12]}",
                    "task_hint": self._task_hint(
                        path, scope.get("query_string") or b"", state["body"]
                    ),
                    **({"error": state["error"]} if state["error"] else {}),
                }
            )

    # -- 内部 -----------------------------------------------------------
    @staticmethod
    def _task_hint(path: str, query: bytes, body: bytes) -> str | None:
        """提取任务 id：响应体 → query string → 路径，逐级回落，全取不到才 None。

        响应体既可能是单个 JSON 对象（`{"task_id": "task-0001"}`），也可能是
        NDJSON 快照（`/v1/audit/export`、`/v1/tasks/{id}/trajectory`）——后者取**首行**。
        """
        hint = HttpRecorder._hint_from_body(body)
        if hint:
            return hint
        hint = HttpRecorder._hint_from_query(query)
        if hint:
            return hint
        match = TASK_IN_PATH.search(path)
        if match:
            return match.group(1)
        return None

    @staticmethod
    def _hint_from_body(body: bytes) -> str | None:
        if not body:
            return None
        text = body.decode("utf-8", errors="replace").strip()
        if not text:
            return None
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            # NDJSON：整段解析失败就只取首行
            first_line = text.splitlines()[0] if text.splitlines() else ""
            try:
                payload = json.loads(first_line)
            except json.JSONDecodeError:
                return None
        if isinstance(payload, dict):
            for key in ("task_id", "id"):
                value = payload.get(key)
                if isinstance(value, str) and value:
                    return value
        return None

    @staticmethod
    def _hint_from_query(query: bytes) -> str | None:
        """`?task_id=task-0001` / `?id=task-0001`（`/v1/audit/export` 的任务在查询串里）。"""
        if not query:
            return None
        try:
            params = parse_qs(query.decode("latin-1"))
        except (UnicodeDecodeError, ValueError):
            return None
        for key in ("task_id", "id"):
            values = params.get(key) or []
            for value in values:
                if isinstance(value, str) and value:
                    return value
        return None

    def _write(self, row: dict[str, Any]) -> None:
        line = json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n"
        with self._lock:
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(line)
                handle.flush()
            self.count += 1


__all__ = ["HttpRecorder", "MAX_BODY_BYTES", "TASK_IN_PATH"]
