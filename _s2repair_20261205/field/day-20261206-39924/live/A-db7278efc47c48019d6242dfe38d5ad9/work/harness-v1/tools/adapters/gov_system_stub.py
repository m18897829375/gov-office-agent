#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公文 / 会议系统集成样板（P1-02 ④，**接口级，不接真实系统**）。

统一接口（真实 OA / 公文系统 / 会议系统只需换 `base_url` + `credentials`）：

    client = GovSystemClient(store_dir=runs/p1-gov)                 # 本地 JSON 落盘（演示/测试）
    client = GovSystemClient(base_url="https://oa.example/api",
                             credentials={"token": "..."})          # 真实系统（HTTP，接口不变）

    client.submit_document(doc_id=..., title=..., content=...,
                           task_id=..., tenant_id=..., idempotency_key=...)
    client.link_meeting(meeting_id=..., minutes=..., task_id=...,
                        document_id=..., idempotency_key=...)
    client.verify_document(doc_id=...)      # 从存储/远端**读回**并重算摘要
    client.verify_meeting(meeting_id=...)

约定：

- **幂等**：`idempotency_key` 必填；同键同请求 → 返回原记录并标 `idempotent_replay=True`；
  同键不同请求 → `GovSystemConflict`（fail-closed，绝不"覆盖"上一次的公文回写）；
- **verify 读回**：`verify_*` 重新读磁盘/远端，重算 `sha256:<hex>` 与写入时摘要比对，
  返回 `ok/digest_matches`，用于 S2 初稿回写与 S3 纪要关联的验收；
- **租户隔离**：记录带 `tenant_id`；跨租户读同一 `doc_id` 视为不存在；
- **不存凭据**：`credentials` 只用于构造 HTTP 头，不写入本地 JSON、不打印；
- 本地 JSON 仅用于离线演示/测试；生产接真实系统时用 HTTP 后端，语义一致。
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

__all__ = [
    "GovSystemClient",
    "GovSystemConflict",
    "GovSystemError",
    "GovSystemNotFound",
    "GovSystemTransportError",
]


# ---------------------------------------------------------------------------
# 错误
# ---------------------------------------------------------------------------
class GovSystemError(RuntimeError):
    """公文/会议系统调用失败（本地存储损坏或远端返回错误）。"""


class GovSystemConflict(GovSystemError):
    """幂等键冲突 / 同一 doc_id 的租户冲突。"""


class GovSystemNotFound(GovSystemError):
    """单据/纪要/关联文档不存在（跨租户同样视为不存在）。"""


class GovSystemTransportError(GovSystemError):
    """HTTP 传输失败（超时/连接失败/非 2xx）。"""


# ---------------------------------------------------------------------------
# 纯函数：摘要 / 时间 / 原子写
# ---------------------------------------------------------------------------
def _sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_json(payload: Mapping[str, Any]) -> str:
    canonical = json.dumps(dict(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return _sha256_text(canonical)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _require_text(name: str, value: Any, *, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ValueError(f"{name} must be a non-empty string")
    return value


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise GovSystemError(f"corrupt gov-system store: {path.name}: {exc}") from exc


# ---------------------------------------------------------------------------
# 传输层（真实系统可替换；默认 urllib，不引入依赖）
# ---------------------------------------------------------------------------
class HttpTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> tuple[int, dict[str, Any]]: ...


class UrllibTransport:
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> tuple[int, dict[str, Any]]:
        request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        try:
            with urllib.request.urlopen(request, timeout=float(timeout)) as response:
                status = int(response.status)
                raw = response.read()
        except urllib.error.HTTPError as exc:
            status = int(exc.code)
            raw = exc.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GovSystemTransportError(
                f"gov-system {method} {url} failed: {type(exc).__name__}"
            ) from exc
        if raw:
            try:
                payload = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise GovSystemTransportError(
                    f"gov-system {method} returned non-JSON (HTTP {status})"
                ) from exc
        else:
            payload = {}
        if not isinstance(payload, dict):
            raise GovSystemTransportError("gov-system response must be a JSON object")
        return status, payload


# ---------------------------------------------------------------------------
# 本地 JSON 后端（离线演示/测试）
# ---------------------------------------------------------------------------
class _LocalBackend:
    def __init__(
        self,
        store_dir: str | Path,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._dir = Path(store_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._documents_path = self._dir / "documents.json"
        self._meetings_path = self._dir / "meetings.json"
        self._idempotency_path = self._dir / "idempotency.json"
        self._clock = clock or _utc_now
        self._lock = threading.RLock()

    # -- 存储 ------------------------------------------------------------
    def _documents(self) -> dict[str, Any]:
        data = _read_json(self._documents_path, {"documents": {}, "next_version": {}})
        if not isinstance(data, dict) or not isinstance(data.get("documents"), dict):
            raise GovSystemError("corrupt gov-system documents store")
        return data

    def _meetings(self) -> dict[str, Any]:
        data = _read_json(self._meetings_path, {"meetings": {}})
        if not isinstance(data, dict) or not isinstance(data.get("meetings"), dict):
            raise GovSystemError("corrupt gov-system meetings store")
        return data

    def _idempotency(self) -> dict[str, Any]:
        data = _read_json(self._idempotency_path, {"keys": {}})
        if not isinstance(data, dict) or not isinstance(data.get("keys"), dict):
            raise GovSystemError("corrupt gov-system idempotency store")
        return data

    # -- 幂等 ------------------------------------------------------------
    def _begin(self, key: str, op: str, request: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str]:
        request_digest = _sha256_json({"op": op, **dict(request)})
        data = self._idempotency()
        entry = data["keys"].get(key)
        if entry is not None:
            if entry.get("op") != op or entry.get("request_sha256") != request_digest:
                raise GovSystemConflict(
                    f"idempotency key {key!r} was used for a different gov-system request"
                )
            response = entry.get("response")
            if not isinstance(response, dict):
                raise GovSystemError("corrupt gov-system idempotency response")
            return dict(response), request_digest
        return None, request_digest

    def _commit(
        self,
        key: str,
        op: str,
        request_digest: str,
        response: Mapping[str, Any],
    ) -> None:
        data = self._idempotency()
        data["keys"][key] = {
            "op": op,
            "request_sha256": request_digest,
            "response": dict(response),
            "created_at": self._clock().isoformat(),
        }
        _atomic_write_json(self._idempotency_path, data)

    # -- 接口 ------------------------------------------------------------
    def submit_document(
        self,
        *,
        doc_id: str,
        title: str,
        content: str,
        task_id: str,
        tenant_id: str,
        idempotency_key: str,
        meta: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        doc_id = _require_text("doc_id", doc_id)
        title = _require_text("title", title, allow_empty=True)
        content = _require_text("content", content, allow_empty=True)
        task_id = _require_text("task_id", task_id)
        tenant_id = _require_text("tenant_id", tenant_id)
        idempotency_key = _require_text("idempotency_key", idempotency_key)
        content_digest = _sha256_text(content)
        request = {
            "doc_id": doc_id,
            "tenant_id": tenant_id,
            "title": title,
            "content_sha256": content_digest,
            "task_id": task_id,
            "meta": dict(meta or {}),
        }
        with self._lock:
            existing, request_digest = self._begin(idempotency_key, "submit_document", request)
            if existing is not None:
                return {**existing, "idempotent_replay": True}

            store = self._documents()
            documents: dict[str, Any] = store["documents"]
            record = documents.get(doc_id)
            now = self._clock().isoformat()
            if record is not None:
                if str(record.get("tenant_id")) != tenant_id:
                    raise GovSystemConflict(
                        f"doc_id {doc_id!r} already belongs to another tenant"
                    )
                version = int(record.get("version") or 1)
                deduplicated = str(record.get("content_sha256")) == content_digest
                if not deduplicated:
                    version += 1
                record = {
                    **record,
                    "title": title,
                    "content": content,
                    "content_sha256": content_digest,
                    "task_id": task_id,
                    "meta": dict(meta or {}),
                    "version": version,
                    "updated_at": now,
                }
            else:
                deduplicated = False
                version = 1
                record = {
                    "doc_id": doc_id,
                    "tenant_id": tenant_id,
                    "title": title,
                    "content": content,
                    "content_sha256": content_digest,
                    "task_id": task_id,
                    "meta": dict(meta or {}),
                    "version": version,
                    "created_at": now,
                    "updated_at": now,
                }
            documents[doc_id] = record
            _atomic_write_json(self._documents_path, store)
            response = {
                "ok": True,
                "system": "gov-system-stub",
                "doc_id": doc_id,
                "tenant_id": tenant_id,
                "version": version,
                "content_sha256": content_digest,
                "task_id": task_id,
                "submitted_at": now,
                "deduplicated": deduplicated,
                "idempotent_replay": False,
            }
            self._commit(idempotency_key, "submit_document", request_digest, response)
            return response

    def link_meeting(
        self,
        *,
        meeting_id: str,
        minutes: str,
        task_id: str,
        tenant_id: str,
        document_id: str | None,
        idempotency_key: str,
        meta: Mapping[str, Any] | None,
    ) -> dict[str, Any]:
        meeting_id = _require_text("meeting_id", meeting_id)
        minutes = _require_text("minutes", minutes, allow_empty=True)
        task_id = _require_text("task_id", task_id)
        tenant_id = _require_text("tenant_id", tenant_id)
        idempotency_key = _require_text("idempotency_key", idempotency_key)
        if document_id is not None:
            document_id = _require_text("document_id", document_id)
        minutes_digest = _sha256_text(minutes)
        request = {
            "meeting_id": meeting_id,
            "tenant_id": tenant_id,
            "minutes_sha256": minutes_digest,
            "task_id": task_id,
            "document_id": document_id,
            "meta": dict(meta or {}),
        }
        with self._lock:
            existing, request_digest = self._begin(idempotency_key, "link_meeting", request)
            if existing is not None:
                return {**existing, "idempotent_replay": True}
            if document_id is not None:
                documents = self._documents()["documents"]
                target = documents.get(document_id)
                if target is None or str(target.get("tenant_id")) != tenant_id:
                    raise GovSystemNotFound(f"linked document not found: {document_id!r}")

            store = self._meetings()
            meetings: dict[str, Any] = store["meetings"]
            record = meetings.get(meeting_id)
            now = self._clock().isoformat()
            if record is not None:
                if str(record.get("tenant_id")) != tenant_id:
                    raise GovSystemConflict(
                        f"meeting_id {meeting_id!r} already belongs to another tenant"
                    )
                version = int(record.get("version") or 1)
                deduplicated = (
                    str(record.get("minutes_sha256")) == minutes_digest
                    and record.get("document_id") == document_id
                )
                if not deduplicated:
                    version += 1
                record = {
                    **record,
                    "minutes": minutes,
                    "minutes_sha256": minutes_digest,
                    "task_id": task_id,
                    "document_id": document_id,
                    "meta": dict(meta or {}),
                    "version": version,
                    "updated_at": now,
                }
            else:
                deduplicated = False
                version = 1
                record = {
                    "meeting_id": meeting_id,
                    "tenant_id": tenant_id,
                    "minutes": minutes,
                    "minutes_sha256": minutes_digest,
                    "task_id": task_id,
                    "document_id": document_id,
                    "meta": dict(meta or {}),
                    "version": version,
                    "created_at": now,
                    "updated_at": now,
                }
            meetings[meeting_id] = record
            _atomic_write_json(self._meetings_path, store)
            response = {
                "ok": True,
                "system": "gov-system-stub",
                "meeting_id": meeting_id,
                "tenant_id": tenant_id,
                "version": version,
                "minutes_sha256": minutes_digest,
                "task_id": task_id,
                "document_id": document_id,
                "linked_at": now,
                "deduplicated": deduplicated,
                "idempotent_replay": False,
            }
            self._commit(idempotency_key, "link_meeting", request_digest, response)
            return response

    def verify_document(
        self,
        *,
        doc_id: str,
        tenant_id: str | None,
        expected_digest: str | None,
    ) -> dict[str, Any]:
        doc_id = _require_text("doc_id", doc_id)
        with self._lock:
            record = self._documents()["documents"].get(doc_id)
        if record is None or (
            tenant_id is not None and str(record.get("tenant_id")) != tenant_id
        ):
            raise GovSystemNotFound(f"document not found: {doc_id!r}")
        content = str(record.get("content") or "")
        actual = _sha256_text(content)
        stored = str(record.get("content_sha256") or "")
        return {
            "ok": actual == stored,
            "system": "gov-system-stub",
            "doc_id": doc_id,
            "tenant_id": record.get("tenant_id"),
            "version": record.get("version"),
            "task_id": record.get("task_id"),
            "content_sha256": actual,
            "stored_sha256": stored,
            "digest_matches": actual == stored,
            "expected_matches": None if expected_digest is None else actual == expected_digest,
            "checked_at": self._clock().isoformat(),
        }

    def verify_meeting(
        self,
        *,
        meeting_id: str,
        tenant_id: str | None,
        expected_digest: str | None,
    ) -> dict[str, Any]:
        meeting_id = _require_text("meeting_id", meeting_id)
        with self._lock:
            record = self._meetings()["meetings"].get(meeting_id)
            documents = self._documents()["documents"]
        if record is None or (
            tenant_id is not None and str(record.get("tenant_id")) != tenant_id
        ):
            raise GovSystemNotFound(f"meeting not found: {meeting_id!r}")
        minutes = str(record.get("minutes") or "")
        actual = _sha256_text(minutes)
        stored = str(record.get("minutes_sha256") or "")
        document_id = record.get("document_id")
        document_linked: bool | None = None
        if document_id is not None:
            target = documents.get(str(document_id))
            document_linked = target is not None and str(
                target.get("tenant_id")
            ) == str(record.get("tenant_id"))
        return {
            "ok": actual == stored and document_linked is not False,
            "system": "gov-system-stub",
            "meeting_id": meeting_id,
            "tenant_id": record.get("tenant_id"),
            "version": record.get("version"),
            "task_id": record.get("task_id"),
            "document_id": document_id,
            "document_linked": document_linked,
            "minutes_sha256": actual,
            "stored_sha256": stored,
            "digest_matches": actual == stored,
            "expected_matches": None if expected_digest is None else actual == expected_digest,
            "checked_at": self._clock().isoformat(),
        }


# ---------------------------------------------------------------------------
# HTTP 后端（真实系统：只换 base_url + credentials）
# ---------------------------------------------------------------------------
class _HttpBackend:
    def __init__(
        self,
        base_url: str,
        credentials: Mapping[str, str] | None,
        *,
        timeout_s: float = 5.0,
        transport: HttpTransport | None = None,
    ) -> None:
        base = str(base_url).rstrip("/")
        if not base.startswith(("http://", "https://")):
            raise ValueError("base_url must be an http(s) URL")
        self._base = base
        self._credentials = {str(k): str(v) for k, v in (credentials or {}).items()}
        self._timeout = float(timeout_s)
        self._transport = transport or UrllibTransport()

    def _headers(self, *, idempotency_key: str | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json", "Content-Type": "application/json"}
        token = self._credentials.get("token") or self._credentials.get("access_token")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        elif self._credentials.get("api_key"):
            headers["X-API-Key"] = self._credentials["api_key"]
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        return headers

    def _call(
        self,
        method: str,
        path: str,
        payload: Mapping[str, Any] | None,
        *,
        idempotency_key: str | None = None,
        query: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        url = self._base + path
        if query:
            clean = {k: v for k, v in query.items() if v is not None}
            if clean:
                url += "?" + urllib.parse.urlencode(clean)
        body = None
        if payload is not None:
            body = json.dumps(dict(payload), ensure_ascii=False).encode("utf-8")
        status, response = self._transport.request(
            method,
            url,
            headers=self._headers(idempotency_key=idempotency_key),
            body=body,
            timeout=self._timeout,
        )
        if status == 404:
            raise GovSystemNotFound(str(response.get("message") or f"not found: {path}"))
        if status == 409:
            raise GovSystemConflict(str(response.get("message") or "conflict"))
        if status < 200 or status >= 300:
            raise GovSystemTransportError(
                f"gov-system {method} {path} returned HTTP {status}"
            )
        if not isinstance(response, dict):
            raise GovSystemTransportError("gov-system response must be a JSON object")
        return response

    def submit_document(self, **kwargs: Any) -> dict[str, Any]:
        response = self._call(
            "POST",
            "/documents",
            {
                "doc_id": kwargs["doc_id"],
                "title": kwargs["title"],
                "content": kwargs["content"],
                "task_id": kwargs["task_id"],
                "tenant_id": kwargs["tenant_id"],
                "meta": dict(kwargs.get("meta") or {}),
            },
            idempotency_key=kwargs["idempotency_key"],
        )
        return {"ok": True, "system": "gov-system-http", **response}

    def link_meeting(self, **kwargs: Any) -> dict[str, Any]:
        response = self._call(
            "POST",
            "/meetings",
            {
                "meeting_id": kwargs["meeting_id"],
                "minutes": kwargs["minutes"],
                "task_id": kwargs["task_id"],
                "tenant_id": kwargs["tenant_id"],
                "document_id": kwargs.get("document_id"),
                "meta": dict(kwargs.get("meta") or {}),
            },
            idempotency_key=kwargs["idempotency_key"],
        )
        return {"ok": True, "system": "gov-system-http", **response}

    def verify_document(
        self, *, doc_id: str, tenant_id: str | None, expected_digest: str | None
    ) -> dict[str, Any]:
        record = self._call(
            "GET", f"/documents/{urllib.parse.quote(doc_id)}", None, query={"tenant_id": tenant_id}
        )
        content = str(record.get("content") or "")
        actual = _sha256_text(content)
        stored = str(record.get("content_sha256") or actual)
        return {
            "ok": actual == stored,
            "system": "gov-system-http",
            "doc_id": doc_id,
            "tenant_id": record.get("tenant_id", tenant_id),
            "version": record.get("version"),
            "task_id": record.get("task_id"),
            "content_sha256": actual,
            "stored_sha256": stored,
            "digest_matches": actual == stored,
            "expected_matches": None if expected_digest is None else actual == expected_digest,
        }

    def verify_meeting(
        self, *, meeting_id: str, tenant_id: str | None, expected_digest: str | None
    ) -> dict[str, Any]:
        record = self._call(
            "GET",
            f"/meetings/{urllib.parse.quote(meeting_id)}",
            None,
            query={"tenant_id": tenant_id},
        )
        minutes = str(record.get("minutes") or "")
        actual = _sha256_text(minutes)
        stored = str(record.get("minutes_sha256") or actual)
        return {
            "ok": actual == stored,
            "system": "gov-system-http",
            "meeting_id": meeting_id,
            "tenant_id": record.get("tenant_id", tenant_id),
            "version": record.get("version"),
            "task_id": record.get("task_id"),
            "document_id": record.get("document_id"),
            "minutes_sha256": actual,
            "stored_sha256": stored,
            "digest_matches": actual == stored,
            "expected_matches": None if expected_digest is None else actual == expected_digest,
        }


# ---------------------------------------------------------------------------
# 统一客户端
# ---------------------------------------------------------------------------
@dataclass
class GovSystemClient:
    """公文/会议系统统一接口；`base_url` 为空时用本地 JSON，给了就走 HTTP。"""

    base_url: str | None = None
    credentials: Mapping[str, str] | None = field(default=None, repr=False)
    store_dir: str | Path | None = None
    clock: Callable[[], datetime] | None = field(default=None, repr=False)
    timeout_s: float = 5.0
    transport: HttpTransport | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if self.base_url:
            self._backend: Any = _HttpBackend(
                self.base_url,
                self.credentials,
                timeout_s=self.timeout_s,
                transport=self.transport,
            )
        else:
            if self.store_dir is None:
                raise ValueError("GovSystemClient requires base_url or store_dir")
            self._backend = _LocalBackend(self.store_dir, clock=self.clock)

    # -- 写 --------------------------------------------------------------
    def submit_document(
        self,
        *,
        doc_id: str,
        title: str,
        content: str,
        task_id: str,
        idempotency_key: str,
        tenant_id: str = "default",
        meta: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """S2 初稿回写：把 `draft.md` 正文写到公文系统并返回版本/摘要。"""
        return self._backend.submit_document(
            doc_id=doc_id,
            title=title,
            content=content,
            task_id=task_id,
            tenant_id=tenant_id,
            idempotency_key=idempotency_key,
            meta=meta,
        )

    def link_meeting(
        self,
        *,
        meeting_id: str,
        minutes: str,
        task_id: str,
        idempotency_key: str,
        tenant_id: str = "default",
        document_id: str | None = None,
        meta: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """S3 纪要关联：把会议纪要挂到会议（可选关联一份已回写的公文）。"""
        return self._backend.link_meeting(
            meeting_id=meeting_id,
            minutes=minutes,
            task_id=task_id,
            tenant_id=tenant_id,
            document_id=document_id,
            idempotency_key=idempotency_key,
            meta=meta,
        )

    # -- verify 读回 ------------------------------------------------------
    def verify_document(
        self,
        doc_id: str,
        *,
        tenant_id: str | None = None,
        expected_digest: str | None = None,
    ) -> dict[str, Any]:
        return self._backend.verify_document(
            doc_id=doc_id, tenant_id=tenant_id, expected_digest=expected_digest
        )

    def verify_meeting(
        self,
        meeting_id: str,
        *,
        tenant_id: str | None = None,
        expected_digest: str | None = None,
    ) -> dict[str, Any]:
        return self._backend.verify_meeting(
            meeting_id=meeting_id, tenant_id=tenant_id, expected_digest=expected_digest
        )
