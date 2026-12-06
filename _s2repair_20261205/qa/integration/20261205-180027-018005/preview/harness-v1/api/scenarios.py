"""场景 API（C3）：把 `ScenarioService` 挂到既有 FastAPI app 上。

- 只新增 `/v1/scenarios/**`，**不改**既有 13 条 path 的语义；
- 统一复用 `api.auth` / `api.errors` / `api.store`；
- 所有响应错误体仍是 `{"error":{code,message,request_id,details?}}`；
- 场景服务**懒初始化**：只有真正请求 `/v1/scenarios/**` 时才建 review.db / 注册写工具，
  不影响既有 628 用例与每次 `create_app` 的开销。
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal, Mapping

from fastapi import FastAPI, Query, Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from gov_harness.models import Verdict, content_digest
from review import (
    GateBlocked,
    IllegalTransition,
    ReasonCodeInvalid,
    ReviewError,
    ReviewForbidden,
    ReviewNotFound,
    ReviewService,
    SelfReviewDenied,
    StateConflict,
)
from scenarios.artifacts import ArtifactWriteError, register
from scenarios.business_tools import BusinessWriteError
from scenarios.contracts import ContractError
from scenarios.generator import (
    FixtureGenerator,
    GenerationError,
    SCENARIO_KEYS,
    normalize_scenario,
)
from scenarios.service import (
    INSTRUCTION_MAX_CHARS,
    MATERIAL_EXTENSIONS,
    MATERIAL_MAX_CHARS,
    MATERIAL_MAX_FILES,
    MaterialRejected,
    ScenarioService,
)

from .auth import Principal, authenticate
from .errors import ApiError

#: DSH 会话证据根目录（`dsh/run_task.run()` 的落盘位置：`<run_root>/dsh/<label>/`）。
#: WP13-B1：扫描逻辑从 `scripts/web_server.py` 迁到这里，成为 API 层的单一来源；
#: `web_server` 仍以同名函数导出（向后兼容），并给任务详情/新端点复用。
DSH_RUN_SUBDIR = "dsh"

#: C3 新增的 path（供 openapi 计数测试与契约检查使用）；D2 在末尾追加 2 条
SCENARIO_PATHS: tuple[str, ...] = (
    "/v1/scenarios/tasks",
    "/v1/scenarios/tasks/{task_id}",
    "/v1/scenarios/tasks/{task_id}/revisions/{revision}",
    "/v1/scenarios/tasks/{task_id}/diff",
    "/v1/scenarios/tasks/{task_id}/submit",
    "/v1/scenarios/tasks/{task_id}/revise",
    "/v1/scenarios/tasks/{task_id}/restore",
    "/v1/scenarios/tasks/{task_id}/finalize",
    "/v1/scenarios/tasks/{task_id}/events",
    "/v1/scenarios/reviews",
    "/v1/scenarios/reviews/{review_id}/decide",
    "/v1/scenarios/audit",
    "/v1/scenarios/meta",
    "/v1/scenarios/samples/{scenario_key}",
    # --- D2（业务 MCP 面）：纯新增，排在既有 14 条之后 ---
    "/v1/scenarios/tasks/open",
    "/v1/scenarios/tasks/{task_id}/drafts",
)


# ---------------------------------------------------------------------------
# DSH 会话证据（只读扫描；WP12 起由 `scripts/web_server.py` 提供，WP13-B1 迁到此处）
# ---------------------------------------------------------------------------
#: B3：会话事件流在 API 侧的有界视图（不把整份 `events.jsonl` 塞给浏览器）。
SESSION_EVENT_LIMIT = 200
SESSION_TEXT_LIMIT = 240
SESSION_STDERR_TAIL = 4000
#: 会话目录里给人看的证据文件（存在哪个列哪个，不伪造）。
SESSION_EVIDENCE_FILES: tuple[str, ...] = (
    "prompt.txt",
    "events.jsonl",
    "stderr.log",
    "meta.json",
    "session.v4.jsonl",
)


def dsh_evidence_root(run_root: str | Path) -> Path:
    """DSH 会话证据目录：`<run_root>/dsh`。"""
    return Path(run_root) / DSH_RUN_SUBDIR


def _session_event_text(value: Any) -> str:
    """把事件里的 input/result/text 归一成一行可读文本（截断由调用方做）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):  # pragma: no cover - 事件里不该有不可序列化对象
        return str(value)


def session_event_items(
    events_path: str | Path | None, *, limit: int = SESSION_EVENT_LIMIT
) -> tuple[list[dict[str, Any]], bool]:
    """读 `events.jsonl` → 有界事件列表 + 是否截断（坏行/缺文件都**不抛错**）。

    每项固定 `{type, tool, call_id, status, text}`：`type` 是 DSH 原始类型
    （`tool_call` / `tool_result` / `text` / `session` / `status` …），`text` 是
    该事件的参数/结果/正文摘要（≤`SESSION_TEXT_LIMIT` 字符）。UI 只读展示。
    """
    if not events_path:
        return [], False
    path = Path(events_path)
    if not path.is_file():
        return [], False
    items: list[dict[str, Any]] = []
    total = 0
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:  # pragma: no cover - 证据文件被占用/删除
        return [], False
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict):
            continue
        total += 1
        if len(items) >= int(limit):
            continue
        kind = str(event.get("type") or "")
        if kind == "tool_call":
            payload = event.get("input")
        elif kind == "tool_result":
            payload = event.get("result")
        else:
            payload = event.get("text") or event.get("message") or event.get("phase")
        items.append(
            {
                "type": kind,
                "tool": event.get("tool"),
                "call_id": event.get("callId"),
                "status": event.get("status"),
                "text": _session_event_text(payload)[:SESSION_TEXT_LIMIT],
            }
        )
    return items, total > len(items)


def _read_stderr_tail(stderr_path: str | Path | None) -> str | None:
    """读 stderr 末尾（只为"失败可见"服务；读不到返回 None，不伪造空串）。"""
    if not stderr_path:
        return None
    path = Path(stderr_path)
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:  # pragma: no cover
        return None
    return text[-SESSION_STDERR_TAIL:]


def _evidence_files(meta_path: Path) -> list[dict[str, Any]]:
    """会话目录里的证据文件清单（存在的才列；name/size 只读）。"""
    files: list[dict[str, Any]] = []
    for name in SESSION_EVIDENCE_FILES:
        path = meta_path.parent / name
        try:
            if path.is_file():
                files.append({"name": name, "size": path.stat().st_size})
        except OSError:  # pragma: no cover
            continue
    return files


def _session_failed(raw: Mapping[str, Any]) -> bool:
    return bool(
        raw.get("launch_error")
        or raw.get("timed_out")
        or raw.get("exit_code") not in (0, None)
    )


def scan_dsh_sessions(
    run_root: str | Path, *, task_id: str | None = None
) -> list[dict[str, Any]]:
    """扫描 `<run_root>/dsh/*/meta.json`，返回 GUI/API 需要的会话证据。

    契约（`docs/gui-dsh.md` §3）：每项固定含
    `label / session_id / business_task_id / stage / elapsed_s / tool_calls /
    write_tools / events / started_at / profile`，另带失败可见字段
    （`exit_code / timed_out / launch_error / stderr_path`）。

    - 目录不存在 / 没有任何会话 → `[]`（**不抛错、不 500**）；
    - 单个 `meta.json` 坏掉（半写入、非 JSON、非对象）→ 跳过该条，其余照常返回；
    - 排序：`started_at` 倒序（最新会话在第一条）；GUI 取第一条匹配 `business_task_id`；
    - WP13-B1：`task_id` 非空时只返回 `business_task_id == task_id` 的会话
      （任务详情/`/sessions` 端点用；`None` 表示不过滤，保持旧行为逐字段不变）；
    - B3（加性）：每条再带 `instruction`（这一轮起草人要求改什么）、
      `material_doc_ids`（这一轮用了哪几篇材料）、`event_items`（有界事件流：
      `tool_call` / `tool_result` / `text` …）、`evidence_files`（会话目录证据文件）
      与 `stderr_tail`（失败时给 stderr 末尾，成功时为 None）。老字段不变。
    """
    base = dsh_evidence_root(run_root)
    if not base.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for meta_path in sorted(base.glob("*/meta.json")):
        try:
            raw = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict):
            continue
        if task_id is not None and str(raw.get("business_task_id") or "") != str(task_id):
            continue
        write_tools = raw.get("write_tools")
        failed = _session_failed(raw)
        events_path = meta_path.parent / "events.jsonl"
        stderr_path = meta_path.parent / "stderr.log"
        event_items, truncated = session_event_items(events_path)
        material_doc_ids = raw.get("material_doc_ids")
        items.append(
            {
                "label": str(raw.get("task_id") or meta_path.parent.name),
                "session_id": raw.get("session_id"),
                "business_task_id": raw.get("business_task_id"),
                "stage": raw.get("stage"),
                "elapsed_s": raw.get("elapsed_s"),
                "tool_calls": raw.get("tool_calls"),
                "write_tools": list(write_tools) if isinstance(write_tools, (list, tuple)) else [],
                "events": raw.get("events"),
                "started_at": raw.get("started_at"),
                "profile": raw.get("profile"),
                # 失败必须显式（UI 红字 + 报告），不得静默当成"没生成"
                "exit_code": raw.get("exit_code"),
                "timed_out": bool(raw.get("timed_out")),
                "launch_error": raw.get("launch_error"),
                "stderr_path": raw.get("stderr_path"),
                # --- B3 加性：指令 / 材料 / 事件流 / 证据文件 / 失败原文 ---
                "instruction": raw.get("instruction"),
                "material_doc_ids": (
                    [str(doc) for doc in material_doc_ids]
                    if isinstance(material_doc_ids, (list, tuple))
                    else []
                ),
                "target_revision": raw.get("target_revision"),
                "dsh_call_id": (
                    (raw.get("_dsh") or {}).get("call_id")
                    if isinstance(raw.get("_dsh"), Mapping)
                    else None
                ),
                "event_items": event_items,
                "event_items_truncated": bool(truncated),
                "evidence_files": _evidence_files(meta_path),
                "stderr_tail": _read_stderr_tail(stderr_path) if failed else None,
            }
        )
    items.sort(
        key=lambda item: (str(item.get("started_at") or ""), str(item.get("label") or "")),
        reverse=True,
    )
    return items


def session_ok(item: Mapping[str, Any] | None) -> bool:
    """一条 DSH 会话证据是否算"成功提交"：无 launch_error、未超时、exit_code == 0。"""
    if not isinstance(item, Mapping):
        return False
    return bool(
        not item.get("launch_error")
        and not item.get("timed_out")
        and item.get("exit_code") == 0
    )


class DraftBody(BaseModel):
    """`POST /v1/scenarios/tasks/{task_id}/drafts` 的请求体（D2）。

    用 pydantic 模型而不是手写校验：类型/枚举错误由 FastAPI 统一成 422
    `schema_invalid`，MCP 侧据此把 4xx 原样透传（不伪造成功）。
    """

    content: str = Field(min_length=1, max_length=200000)
    revision: int | Literal["next"] | None = None
    expected_parent: int | None = Field(default=None, ge=0)
    expected_input_digest: str | None = None
    source: Literal["generated", "revised", "manual"] = "generated"
    assemble: bool = True
    # WP8（e199）：DSH 写工具把 `content`（markdown 正文）与 `output`（结构化事实）
    # 分开传递 —— 与 `biz.draft.validate` 的 `output` 同口径。缺省 None 时行为不变
    # （服务端按 content 派生，见 `ScenarioService.commit_draft`）。
    output: dict[str, Any] | None = None


class MessageBody(BaseModel):
    """`POST /v1/scenarios/tasks/{task_id}/messages` 的请求体（B3）。

    - `instruction`：起草人给 AI 的「继续修改」指令（1..`INSTRUCTION_MAX_CHARS` 字）；
    - `submit`：改完是否顺便提交人审（默认否；**不会**自动批准/定稿）。
    """

    instruction: str = Field(min_length=1, max_length=INSTRUCTION_MAX_CHARS)
    submit: bool = False


class MaterialBody(BaseModel):
    """`POST /v1/scenarios/tasks/{task_id}/materials` 的请求体（B3，v0 只收纯文本）。

    `name` 只是材料标题（不落文件系统、不解析），类型/编码白名单由
    `ScenarioService.add_material()` 再校验一次（Pydantic 只挡粗糙的长度/类型）。
    """

    name: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=1, max_length=MATERIAL_MAX_CHARS)


#: 既有 API 的 SSE 口径（与 api/app.py 的 SSE_EVENT_BY_KIND 保持一致；不改既有端点）
_CONTROL_EVENT_MAP: dict[str, str] = {
    "decision.made": "tool.call",
    "tool.executed": "tool.result",
    "tool.failed": "tool.result",
    "verify.failed": "tool.result",
    "compensation.applied": "tool.result",
    "approval.requested": "approval.requested",
    "approval.resolved": "approval.resolved",
}


@dataclass
class ScenarioOptions:
    """场景层可注入项；默认使用夹具生成器（C3/C4 演示），C5 注入真引擎生成器。"""

    generator: Any | None = None
    generator_factory: Callable[[Any], Any] | None = None
    sla_hours: float = 24.0
    artifacts_root: str | Path | None = None
    review_db_path: str | Path | None = None
    review_audit_path: str | Path | None = None
    clock: Any | None = None
    #: WP13-B1：DSH 会话证据根目录（`<root>/dsh/*/meta.json`）。给了才把
    #: `sessions` / `generation_status` 挂到任务详情，并让 `/tasks/{id}/sessions` 出数据；
    #: `None`（缺省）时任务详情只有空 `sessions`，与老调用方零影响。
    dsh_evidence_root: str | Path | None = None


class ScenarioApp:
    """懒装配的 ScenarioService 容器。"""

    def __init__(self, state: Any, options: ScenarioOptions) -> None:
        self._state = state
        self._options = options
        self._service: ScenarioService | None = None
        self._lock = threading.Lock()

    def service(self) -> ScenarioService:
        with self._lock:
            if self._service is None:
                rt = self._state.rt
                review = ReviewService.from_runtime(
                    rt,
                    sla_hours=self._options.sla_hours,
                    db_path=self._options.review_db_path,
                    audit_path=self._options.review_audit_path,
                    clock=self._options.clock,
                )
                if self._options.generator is not None:
                    generator = self._options.generator
                elif self._options.generator_factory is not None:
                    generator = self._options.generator_factory(rt)
                else:
                    generator = FixtureGenerator()
                if self._options.artifacts_root is not None:
                    register(rt, self._options.artifacts_root)
                self._service = ScenarioService(
                    rt=rt,
                    api_store=self._state.api,
                    review=review,
                    generator=generator,
                    sla_hours=self._options.sla_hours,
                    dsh_evidence_root=self._options.dsh_evidence_root,
                )
            return self._service


def _translate(exc: BaseException) -> ApiError:
    if isinstance(exc, ApiError):
        return exc
    if isinstance(exc, ContractError):
        return ApiError(
            "schema_invalid",
            f"{exc.scenario}/{exc.part}: {exc.message}"[:300],
            {"scenario": exc.scenario, "part": exc.part, "path": exc.path},
        )
    if isinstance(exc, ReviewNotFound):
        return ApiError("not_found", str(exc)[:300])
    if isinstance(exc, SelfReviewDenied):
        return ApiError(
            "policy_denied", str(exc)[:300], {"reason": "self_review_denied"}
        )
    if isinstance(exc, ReviewForbidden):
        return ApiError("policy_denied", str(exc)[:300], {"reason": "forbidden"})
    if isinstance(exc, GateBlocked):
        return ApiError(
            "state_conflict", str(exc)[:300], {"reason": "s2_validation_failed" if str(exc).startswith("s2_validation:") else "citation_check_failed"}
        )
    if isinstance(exc, (StateConflict, IllegalTransition)):
        return ApiError("state_conflict", str(exc)[:300])
    if isinstance(exc, ReasonCodeInvalid):
        return ApiError(
            "invalid_request", str(exc)[:300], {"reason": "invalid_reason_code"}
        )
    if isinstance(exc, GenerationError):
        # WP13-B1：DSH 失败不再一律 502。`DSHGenerator` 抛的子类自带 `api_code`
        # 与 `reason`（超时 → 504 `tool_timeout`；状态冲突 → 409 `state_conflict`），
        # 其余仍是 502 `upstream_unavailable`；**任何分支都不会回退到 fixture/real**。
        code = str(getattr(exc, "api_code", "") or "upstream_unavailable")
        reason = str(getattr(exc, "reason", "") or "generation_failed")
        return ApiError(code, str(exc)[:300], {"reason": reason})
    if isinstance(exc, ArtifactWriteError):
        return ApiError(
            "internal", str(exc)[:300], {"reason": "artifact_write_failed"}
        )
    if isinstance(exc, BusinessWriteError):
        # 网关拒（策略/密级/未注册）→ 403；执行超时 → 504；其余（读回不一致、执行失败）→ 500
        # 且不假装成功。状态冲突（IllegalTransition / StateConflict）在上面已单独映射 409。
        result = getattr(exc, "result", None)
        if getattr(result, "verdict", None) is Verdict.DENY:
            return ApiError(
                "policy_denied", str(exc)[:300], {"reason": "gateway_denied"}
            )
        error_kind = getattr(result, "error_kind", None)
        if getattr(error_kind, "value", error_kind) == "timeout":
            return ApiError(
                "tool_timeout", str(exc)[:300], {"reason": "gateway_timeout"}
            )
        return ApiError(
            "internal", str(exc)[:300], {"reason": "business_write_failed"}
        )
    if isinstance(exc, MaterialRejected):
        # B3：文本材料被拒（类型/编码/大小/篇数/名称）→ 400 + 稳定 reason 码，
        # 不静默收下、也不当成 500。
        return ApiError(
            "invalid_request", str(exc)[:300], {"reason": exc.reason}
        )
    if isinstance(exc, ValueError):
        return ApiError("invalid_request", str(exc)[:300])
    if isinstance(exc, ReviewError):
        return ApiError("state_conflict", str(exc)[:300])
    return ApiError("internal", f"{type(exc).__name__}: {exc}"[:300])


def _run(fn: Callable[[], Any]) -> Any:
    try:
        return fn()
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001 - 统一错误体
        raise _translate(exc) from exc


async def _run_async(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return await run_in_threadpool(fn, *args, **kwargs)
    except ApiError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise _translate(exc) from exc


def _check_page(limit: int, offset: int) -> None:
    if limit < 1 or limit > 100:
        raise ApiError("invalid_request", "limit must be in 1..100")
    if offset < 0:
        raise ApiError("invalid_request", "offset must be >= 0")


def _sse_frame(index: int, item: dict[str, Any]) -> bytes:
    payload = {**item["payload"], "chain": item["chain"]}
    data = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return f"id: {index}\nevent: {item['event']}\ndata: {data}\n\n".encode("utf-8")


def _merged_events(
    service: ScenarioService, task_id: str, actor: Principal
) -> list[dict[str, Any]]:
    review_events, control_events = service.event_sources(task_id, actor.subject)
    items: list[dict[str, Any]] = []
    for event in control_events:
        kind = str(event.get("kind"))
        items.append(
            {
                "chain": "control",
                "ts": str(event.get("ts") or ""),
                "event": _CONTROL_EVENT_MAP.get(kind, f"audit.{kind}"),
                "payload": event,
            }
        )
    for event in review_events:
        items.append(
            {
                "chain": "review",
                "ts": str(event.get("ts") or ""),
                "event": str(event.get("kind")),
                "payload": event,
            }
        )
    items.sort(
        key=lambda item: (
            item["ts"],
            item["chain"],
            int(item["payload"].get("seq") or 0),
        )
    )
    return items


def attach_scenario_api(
    app: FastAPI, state: Any, options: ScenarioOptions | None = None
) -> ScenarioApp:
    """把 `/v1/scenarios/**` 挂到既有 app；返回懒装配容器。"""
    scenario_app = ScenarioApp(state, options or ScenarioOptions())
    state.scenarios = scenario_app
    app.state.gov.scenarios = scenario_app

    def _principal(request: Request) -> Principal:
        principal = authenticate(
            authorization=request.headers.get("Authorization"),
            dev_subject_header=request.headers.get("X-Subject-JSON"),
            keys=state.keys,
            dev_subject=state.dev_subject,
            provider=state.auth_provider,
        )
        request.state.auth_mode = principal.auth_method
        return principal

    async def _json_body(request: Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except Exception as exc:  # noqa: BLE001
            raise ApiError(
                "invalid_request", "request body must be valid JSON"
            ) from exc
        if not isinstance(data, dict):
            raise ApiError("invalid_request", "request body must be a JSON object")
        return data

    async def _optional_json_body(request: Request) -> dict[str, Any]:
        """空 body → `{}`（供既有端点做加性可选参数，老调用方不需要改）。"""
        raw = await request.body()
        if not raw or not raw.strip():
            return {}
        try:
            data = json.loads(raw)
        except Exception as exc:  # noqa: BLE001
            raise ApiError(
                "invalid_request", "request body must be valid JSON"
            ) from exc
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise ApiError("invalid_request", "request body must be a JSON object")
        return data

    def _service() -> ScenarioService:
        return scenario_app.service()

    from api.file_library import attach_library
    attach_library(app, _principal, _service, _run_async)

    def _creation_replay(payload):
        return JSONResponse(status_code=200, content=payload, headers={"Idempotent-Replay": "true"})

    def _legacy_creation(scope, key, digest, actor):
        old = state.api.idempotency_get(scope, key)
        if not old or not old["resource_id"]:
            return None
        try:
            task = _service().review.get_task(old["resource_id"], actor, include_content=False)
        except (ReviewNotFound, ReviewForbidden):
            return None
        if task["tenant_id"] != actor.tenant_id or task["created_by"] != actor.user_id:
            return None
        if old["body_digest"] != digest:
            raise ApiError("idempotency_conflict", "same Idempotency-Key with different body")
        return _creation_replay(json.loads(old["response_json"]))

    async def _creation_failure(scope, key, task_id, actor, exc, *, replay=False):
        failure = {"code": exc.code, "message": exc.message, "details": exc.details}
        state.api.record_creation(scope, key, task_id, {"phase": "failed", **failure})
        if task_id and exc.code in ("tool_timeout", "upstream_unavailable", "state_conflict"):
            try:
                draft = await _run_async(_service().confirmed_interrupted_draft, task_id, actor, content_digest([scope, key]))
            except ApiError:
                # A readback failure cannot replace the original generation error.
                raise exc
            if draft:
                payload = {**draft, "generation_error": failure, "idempotent_replay": False}
                state.api.record_creation(scope, key, task_id, {"phase": "done", "payload": payload})
                return _creation_replay(payload) if replay else JSONResponse(status_code=201, content=payload)
        raise exc

    # -- 任务 -----------------------------------------------------------
    @app.post("/v1/scenarios/tasks", status_code=201)
    async def create_scenario_task(request: Request) -> JSONResponse:
        principal = _principal(request)
        idem_key = request.headers.get("Idempotency-Key")
        if not idem_key or not idem_key.strip():
            raise ApiError(
                "invalid_request",
                "Idempotency-Key header is required for POST /v1/scenarios/tasks",
            )
        body = await _json_body(request)
        digest = content_digest(body)
        scenario_key = str(body.get("scenario") or "").strip().upper()
        if scenario_key not in SCENARIO_KEYS:
            raise ApiError(
                "invalid_request",
                f"unknown scenario: {scenario_key!r}",
                {"allowed": list(SCENARIO_KEYS)},
            )
        input_data = body.get("input")
        if not isinstance(input_data, dict):
            raise ApiError("invalid_request", "input must be a JSON object")
        sla_hours: float | None = None
        if body.get("sla_hours") is not None:
            try:
                sla_hours = float(body["sla_hours"])
            except (TypeError, ValueError) as exc:
                raise ApiError(
                    "invalid_request", "sla_hours must be numeric"
                ) from exc
        service = _service()
<<<<<<< current
        picks = body.get("library_files", [])
        if picks:
            if scenario_key != "S2" or not isinstance(picks,list) or len(picks)+len(input_data.get("references") or [])>3:
                raise ApiError("invalid_request","S2 最多采用三篇材料")
            refs = list(input_data.get("references") or [])
            for pick in picks:
                if not isinstance(pick,dict) or not isinstance(pick.get("id"),str) or type(pick.get("version")) is not int:
                    raise ApiError("invalid_request","材料必须指定文件与版本")
                refs.append(await _run_async(service.library.reference,principal.subject,pick["id"],pick["version"]))
            input_data = {**input_data,"references":refs}
        result = await _run_async(
            service.create,
            scenario_key=scenario_key,
            input_data=input_data,
            actor=principal.subject,
            title=body.get("title"),
            submit=bool(body.get("submit", False)),
            assemble=bool(body.get("assemble", True)),
            sla_hours=sla_hours,
        )
        payload = {**result, "idempotent_replay": False}
        state.api.idempotency_put(
            "scenario_tasks", idem_key, digest, result["task_id"], payload
        )
        return JSONResponse(status_code=201, content=payload)
||||||| A
        result = await _run_async(
            service.create,
            scenario_key=scenario_key,
            input_data=input_data,
            actor=principal.subject,
            title=body.get("title"),
            submit=bool(body.get("submit", False)),
            assemble=bool(body.get("assemble", True)),
            sla_hours=sla_hours,
        )
        payload = {**result, "idempotent_replay": False}
        state.api.idempotency_put(
            "scenario_tasks", idem_key, digest, result["task_id"], payload
        )
        return JSONResponse(status_code=201, content=payload)
=======
        actor = principal.subject
        scope = "scenario_tasks:" + content_digest([actor.tenant_id, actor.user_id])
        create_args = {
            "scenario_key": scenario_key, "input_data": input_data, "actor": actor, "title": body.get("title"),
            "submit": bool(body.get("submit", False)), "assemble": bool(body.get("assemble", True)),
            "sla_hours": sla_hours,
        }
        with state.api.creation_owner(scope, idem_key) as owner:
            row = state.api.idempotency_get(scope, idem_key)
            if row and row["body_digest"] != digest:
                raise ApiError("idempotency_conflict", "same Idempotency-Key with different body")
            if not owner:
                raise ApiError("state_conflict", "创建请求仍在处理，请使用相同请求键重试",
                               {"reason": "creation_pending", "task_id": row["resource_id"] if row else None})
            if not row:
                legacy = _legacy_creation("scenario_tasks", idem_key, digest, actor)
                if legacy is not None:
                    return legacy
                if not service.supports_creation_recovery(scenario_key):
                    # Other existing paths remember success only; a transient failure can retry the same key.
                    result = await _run_async(service.create, **create_args)
                    payload = {**result, "idempotent_replay": False}
                    state.api.idempotency_put(scope, idem_key, digest, result["task_id"],
                                              {"phase": "done", "payload": payload})
                    return JSONResponse(status_code=201, content=payload)
                state.api.idempotency_put(scope, idem_key, digest, None, {"phase": "running"})
            else:
                saved = json.loads(row["response_json"])
                if saved["phase"] == "done":
                    return _creation_replay(saved["payload"])
                if saved["phase"] == "failed":
                    failure = ApiError(saved["code"], saved["message"], saved.get("details"))
                    return await _creation_failure(scope, idem_key, row["resource_id"], actor, failure, replay=True)
                # No live worker holds this request. Recover its own task or persist a terminal failure.
                interrupted = ApiError("upstream_unavailable", "上次创建中断，请检查原任务",
                                       {"reason": "creator_worker_stopped", "task_id": row["resource_id"]})
                return await _creation_failure(scope, idem_key, row["resource_id"], actor, interrupted)

            task_id = None
            def on_open(value):
                nonlocal task_id
                task_id = value
                state.api.record_creation(scope, idem_key, value, {"phase": "running"})

            try:
                result = await _run_async(
                    service.create_for_request, on_open, content_digest([scope, idem_key]),
                    **create_args,
                )
            except ApiError as exc:
                return await _creation_failure(scope, idem_key, task_id, actor, exc)

            payload = {**result, "idempotent_replay": False}
            state.api.record_creation(scope, idem_key, result["task_id"], {"phase": "done", "payload": payload})
            return JSONResponse(status_code=201, content=payload)
>>>>>>> D

    # -- 任务（D2：先开任务、再落稿；纯新增，排在既有路由之前以便字面量匹配） --
    @app.post("/v1/scenarios/tasks/open", status_code=201)
    async def open_scenario_task(request: Request) -> JSONResponse:
        """只建任务、不生成不落稿（D2 业务 MCP 面的入口）。

        鉴权与 `POST /v1/scenarios/tasks` 相同（任何已认证主体，通常是 clerk）；
        带 `Idempotency-Key` 时同键同 body 重放返回同一任务（200 + `Idempotent-Replay`）。
        """
        principal = _principal(request)
        idem_key = request.headers.get("Idempotency-Key")
        if not idem_key or not idem_key.strip():
            raise ApiError(
                "invalid_request",
                "Idempotency-Key header is required for POST /v1/scenarios/tasks/open",
            )
        body = await _json_body(request)
        digest = content_digest(body)
        open_scope = "scenario_open:" + content_digest([principal.subject.tenant_id, principal.subject.user_id])
        with state.api.creation_owner(open_scope, idem_key) as owner:
            if not owner:
                raise ApiError("state_conflict", "原任务正在创建", {"reason": "creation_pending"})
            existing = state.api.idempotency_get(open_scope, idem_key)
            if existing is not None:
                if existing["body_digest"] != digest:
                    raise ApiError(
                        "idempotency_conflict",
                        "same Idempotency-Key with different body",
                        {"key": idem_key, "resource_id": existing.get("resource_id")},
                    )
                payload = json.loads(existing["response_json"])
                return JSONResponse(
                    status_code=200,
                    content=payload,
                    headers={"Idempotent-Replay": "true"},
                )
            legacy = _legacy_creation("scenario_open", idem_key, digest, principal.subject)
            if legacy is not None:
                return legacy
            scenario_key = str(body.get("scenario") or "").strip().upper()
            if scenario_key not in SCENARIO_KEYS:
                raise ApiError(
                    "invalid_request",
                    f"unknown scenario: {scenario_key!r}",
                    {"allowed": list(SCENARIO_KEYS)},
                )
            input_data = body.get("input")
            if not isinstance(input_data, dict):
                raise ApiError("invalid_request", "input must be a JSON object")
            sla_hours: float | None = None
            if body.get("sla_hours") is not None:
                try:
                    sla_hours = float(body["sla_hours"])
                except (TypeError, ValueError) as exc:
                    raise ApiError(
                        "invalid_request", "sla_hours must be numeric"
                    ) from exc
            result = await _run_async(
                _service().open_task,
                scenario_key=scenario_key,
                input_data=input_data,
                actor=principal.subject,
                title=body.get("title"),
                sla_hours=sla_hours,
            )
            state.api.idempotency_put(
                open_scope, idem_key, digest, result["task_id"], result
            )
            return JSONResponse(status_code=201, content=result)

    @app.get("/v1/scenarios/tasks")
    def list_scenario_tasks(
        request: Request,
        task_state: str | None = Query(None, alias="state"),
        scenario: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        principal = _principal(request)
        _check_page(limit, offset)
        return _run(
            lambda: _service().list_tasks(
                principal.subject,
                state=task_state,
                scenario_key=scenario,
                limit=limit,
                offset=offset,
            )
        )

    @app.get("/v1/scenarios/tasks/{task_id}")
    def get_scenario_task(task_id: str, request: Request) -> dict[str, Any]:
        principal = _principal(request)
        return _run(lambda: _service().get_task(task_id, principal.subject))

    @app.get("/v1/scenarios/tasks/{task_id}/sessions", include_in_schema=False)
    def get_scenario_task_sessions(task_id: str, request: Request) -> dict[str, Any]:
        """任务 ↔ DSH 会话证据（WP13-B1，只读）。

        - 认证/可见性口径与 `GET /v1/scenarios/tasks/{task_id}` 完全一致（不可见 → 404）；
        - 只读扫描 `<dsh_evidence_root>/dsh/*/meta.json`，按 `business_task_id == task_id`
          过滤（复用 `scan_dsh_sessions`），无会话时返回 `{"items": [], "total": 0}`，不 500；
        - 响应另带 `generation_status`（committed / failed / unknown）与 `session` 摘要；
        - `include_in_schema=False`：`api/openapi.json` 的 path 计数契约不变。
        """
        principal = _principal(request)
        return _run(lambda: _service().task_sessions(task_id, principal.subject))

    @app.get("/v1/scenarios/tasks/{task_id}/revisions/{revision}")
    def get_scenario_revision(
        task_id: str, revision: int, request: Request
    ) -> dict[str, Any]:
        principal = _principal(request)
        return _run(
            lambda: _service().get_revision(task_id, revision, principal.subject)
        )

    @app.get("/v1/scenarios/tasks/{task_id}/diff")
    def get_scenario_diff(
        task_id: str,
        request: Request,
        from_revision: int | None = Query(None, alias="from"),
        to_revision: int | None = Query(None, alias="to"),
    ) -> dict[str, Any]:
        principal = _principal(request)
        return _run(
            lambda: _service().diff(
                task_id,
                principal.subject,
                from_revision=from_revision,
                to_revision=to_revision,
            )
        )

    @app.post("/v1/scenarios/tasks/{task_id}/submit")
    async def submit_scenario_task(task_id: str, request: Request) -> dict[str, Any]:
        principal = _principal(request)
        # D2：body 明确给 `{"gateway": true}` 时走网关工具 `biz.draft.submit`
        # （1 行 tool_calls + journal begin/commit，幂等键 {task}:{rev}:submit）；
        # 不给 body / 不给该字段 → 保持 C3 既有行为不变（老调用方零影响）。
        body = await _optional_json_body(request)
        if body.get("gateway") is True:
            return await _run_async(
                _service().submit_via_gateway, task_id, principal.subject, body.get("expected_revision")
            )
        return await _run_async(
            _service().submit, task_id, principal.subject, body.get("expected_revision")
        )

    @app.post("/v1/scenarios/tasks/{task_id}/drafts")
    async def commit_scenario_draft(
        task_id: str, request: Request, body: DraftBody
    ) -> dict[str, Any]:
        """落一版 `draft.md` 并记 revision（D2，经网关业务写工具）。

        - `revision` 缺省 / `"next"` → 当前 head + 1（显式给整数才能靠幂等键去重）；
        - `source=revised` → 走 `biz.revision.revise`，其余走 `biz.draft.write`；
        - 返回 200 `{task_id, revision, validation, artifact, content, ...凭证}`。
        """
        principal = _principal(request)
        revision = None if body.revision in (None, "next") else int(body.revision)
        return await _run_async(
            _service().commit_draft,
            task_id,
            revision=revision,
            content=body.content,
            actor=principal.subject,
            source=body.source,
            assemble=body.assemble,
            output=body.output,
            initial_write_key=request.headers.get("Idempotency-Key"),
            expected_parent=body.expected_parent, expected_input_digest=body.expected_input_digest,
            via_gateway=True,
        )

    @app.post("/v1/scenarios/tasks/{task_id}/revise")
    async def revise_scenario_task(task_id: str, request: Request) -> dict[str, Any]:
        principal = _principal(request)
        body = await _json_body(request)
        service = _service()
        return await _run_async(
            service.revise,
            task_id,
            principal.subject,
            mode=str(body.get("mode") or "regenerate"),
            expected_revision=body.get("expected_revision"),
            content=body.get("content"),
            instruction=body.get("instruction"),
            assemble=bool(body.get("assemble", True)),
        )

    @app.post("/v1/scenarios/tasks/{task_id}/messages", include_in_schema=False)
    async def message_scenario_task(
        task_id: str, request: Request, body: MessageBody
    ) -> dict[str, Any]:
        """B3「继续修改」：把起草人的指令交给 AI，起一个新 revision（可选顺便提交）。

        - 允许 `draft` / `rejected` / `final`（`final` 起新周期，旧 final 只读）；
        - `pending_review` / `approved` → **409 `state_conflict`**（先走人审，系统不绕审）；
        - 非创建人 → 403；跨租户/不存在 → 404（与 `GET /tasks/{id}` 同口径）；
        - `submit=true`：若 DSH 会话里模型已按契约自行提交，本端点**复用那张待审单**
          （不会因"重复提交"给 409 假失败）；否则由服务端 `submit`；
        - 返回 `{task_id, revision, session_id, state}`（另带加性字段：
          `instruction` / `parent_revision` / `review_id` / `generation_status` …）；
        - **没有** `biz_finalize` / 批准能力：本端点只会 revise（+ 可选 submit）；
        - `include_in_schema=False`：与 `/sessions`、`/dsh-sessions` 同口径，
          不改 `api/openapi.json` 的 path 计数契约（B3 不改 `api/openapi.json`）。
        """
        principal = _principal(request)
        return await _run_async(
            _service().add_message,
            task_id,
            principal.subject,
            instruction=body.instruction,
            submit=bool(body.submit),
        )

    @app.post("/v1/scenarios/tasks/{task_id}/materials", include_in_schema=False)
    async def add_scenario_material(
        task_id: str, request: Request, body: MaterialBody
    ) -> dict[str, Any]:
        """B3 附件（v0 只收**纯文本**材料）：写进任务输入 `references`，下次 revise 带上。

        - 仅 `draft` 接受；其余状态 → **409**（审核中/已批准不得补料）；
        - 仅创建人 → 403；非 S2 → 400 `material_scenario_unsupported`；
        - 白名单：`.txt/.md/.markdown/.text`、≤3 篇、每篇 ≤8000 字、纯文本（无 NUL）；
        - 返回材料列表 `{task_id, state, doc_id, materials, total, limits}`；
        - **不加**任意文件系统/上传执行入口：`name` 只作标题，不落盘、不解析。
        """
        principal = _principal(request)
        return await _run_async(
            _service().add_material,
            task_id,
            principal.subject,
            name=body.name,
            text=body.text,
        )

    @app.post("/v1/scenarios/tasks/{task_id}/restore")
    async def restore_scenario_task(task_id: str, request: Request) -> dict[str, Any]:
        principal = _principal(request)
        body = await _json_body(request)
        raw_revision = body.get("revision")
        try:
            revision = int(raw_revision)
        except (TypeError, ValueError) as exc:
            raise ApiError(
                "invalid_request", "revision must be an integer"
            ) from exc
        service = _service()
        return await _run_async(
            service.restore, task_id, revision, principal.subject
        )

    @app.post("/v1/scenarios/tasks/{task_id}/finalize")
    async def finalize_scenario_task(task_id: str, request: Request) -> dict[str, Any]:
        principal = _principal(request)
        return await _run_async(
            _service().finalize, task_id, principal.subject
        )

    @app.get("/v1/scenarios/tasks/{task_id}/events")
    def scenario_events(
        task_id: str,
        request: Request,
        follow: int = 1,
        idle: int = 60,
    ) -> StreamingResponse:
        principal = _principal(request)
        if follow not in (0, 1):
            raise ApiError("invalid_request", "follow must be 0 or 1")
        if idle < 1 or idle > 300:
            raise ApiError("invalid_request", "idle must be in 1..300")
        last_id = 0
        raw_last = request.headers.get("Last-Event-ID")
        if raw_last:
            try:
                last_id = int(raw_last)
            except ValueError as exc:
                raise ApiError(
                    "invalid_request", "Last-Event-ID must be an integer"
                ) from exc
            if last_id < 0:
                raise ApiError("invalid_request", "Last-Event-ID must be >= 0")
        service = _service()
        try:
            initial = _merged_events(service, task_id, principal)
        except Exception as exc:  # noqa: BLE001
            raise _translate(exc) from exc

        def _iter() -> Any:
            for index, item in enumerate(initial, start=1):
                if index <= last_id:
                    continue
                yield _sse_frame(index, item)
            if follow == 0:
                yield b"event: end\ndata: {}\n\n"
                return
            snapshot = initial
            seen = len(snapshot)
            last_change = time.monotonic()
            while time.monotonic() - last_change < idle:
                time.sleep(0.5)
                try:
                    current = _merged_events(service, task_id, principal)
                except Exception:  # noqa: BLE001 - 客户端断开/任务不可见时收尾
                    break
                if len(current) > len(snapshot):
                    new_items = current[len(snapshot) :]
                    snapshot = current
                    for offset, item in enumerate(new_items, start=seen + 1):
                        yield _sse_frame(offset, item)
                    seen = len(current)
                    last_change = time.monotonic()
            yield b"event: end\ndata: {}\n\n"

        return StreamingResponse(
            _iter(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache"},
        )

    # -- 审批 -----------------------------------------------------------
    @app.get("/v1/scenarios/reviews")
    def list_scenario_reviews(
        request: Request,
        status: str = "pending",
        scenario: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        principal = _principal(request)
        _check_page(limit, offset)
        # E193：对外文档与状态机里这个队列叫 "pending_review"；`review` 层的队列
        # 参数沿用 "pending"。这里做同义归一，两种写法都能查到同一批待审。
        queue_status = {"pending_review": "pending"}.get(str(status or "").strip(), status)
        return _run(
            lambda: _service().list_queue(
                principal.subject,
                status=queue_status,
                scenario_key=scenario,
                limit=limit,
                offset=offset,
            )
        )

    @app.post("/v1/scenarios/reviews/{review_id}/decide")
    async def decide_scenario_review(
        review_id: str, request: Request
    ) -> dict[str, Any]:
        principal = _principal(request)
        body = await _json_body(request)
        decision = body.get("decision")
        if not isinstance(decision, str) or not decision.strip():
            raise ApiError("invalid_request", "decision is required")
        service = _service()
        return await _run_async(
            service.decide,
            review_id,
            principal.subject,
            decision=decision,
            reason_code=body.get("reason_code"),
            reason_text=body.get("reason_text"),
            confirmed_decisions=body.get("confirmed_decisions"),
        )

    # -- 审计 / meta / 样例 ---------------------------------------------
    @app.get("/v1/scenarios/audit")
    def export_scenario_audit(
        request: Request, task_id: str | None = None
    ) -> Response:
        principal = _principal(request)
        events, info = _run(
            lambda: _service().audit(task_id, principal.subject)
        )
        body = "".join(
            json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n"
            for event in events
        )
        filename = (
            f"review-audit-{task_id}.jsonl" if task_id else "review-audit.jsonl"
        )
        headers = {
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Chain-Ok": "true" if info.get("chain_ok") else "false",
            "X-Chain-Events": str(len(events)),
        }
        if info.get("first_broken_seq") is not None:
            headers["X-Chain-Broken-Seq"] = str(info["first_broken_seq"])
        return Response(
            content=body.encode("utf-8"),
            media_type="application/x-ndjson",
            headers=headers,
        )

    @app.get("/v1/scenarios/meta")
    def scenario_meta(request: Request) -> dict[str, Any]:
        principal = _principal(request)
        return _run(lambda: _service().meta(principal))

    @app.get("/v1/scenarios/samples/{scenario_key}")
    def scenario_samples(scenario_key: str, request: Request) -> dict[str, Any]:
        _principal(request)
        return _run(lambda: _service().samples(scenario_key))

    return scenario_app


DEFERRED_APPROVAL_PATHS: tuple[str, ...] = (
    "/v1/approvals/deferred",
    "/v1/approvals/deferred/{approval_id}",
    "/v1/approvals/deferred/{approval_id}/decide",
)

__all__ = [
    "DEFERRED_APPROVAL_PATHS",
    "DSH_RUN_SUBDIR",
    "SCENARIO_PATHS",
    "SESSION_EVENT_LIMIT",
    "SESSION_EVIDENCE_FILES",
    "SESSION_STDERR_TAIL",
    "ScenarioApp",
    "ScenarioOptions",
    "attach_scenario_api",
    "dsh_evidence_root",
    "scan_dsh_sessions",
    "session_event_items",
    "session_ok",
]

