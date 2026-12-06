"""M6-b 对外 API v1（ASGI 应用工厂）。

M6-b 收口（相对 M6-a）：
- 预检改用网关公开的 `validate_call()`（不再调用私有 `_validate`）；
- 审批执行改用网关 `pre_approved` 执行位（不再用「包装策略 + 审计下自治」拼放行）；
- 审批执行复用 202 时的占位 `call_id` → **一次调用只有一行 `tool_calls`、一条 trajectory**；
- 新增 `GET /v1/approvals`（审批队列）、`POST /v1/tasks/{id}/cancel`、`GET /v1/tasks/{id}/events`（SSE）。

设计要点（与 08 契约对齐，逐条在 README 说明）：
- 审批是**两阶段**：M1 网关是同步审批（无异步状态机），因此 API 自己在 `api_pending`
  里保存参数，`202` 之后由 `/v1/approvals/{id}/decide` 再执行；
- 所有错误体统一 `{"error":{code,message,request_id,details?}}`；
- `Idempotency-Key` 只用于**创建型**接口（本版：POST /v1/tasks）。
"""

from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse

from gov_harness.cli import Runtime
from gov_harness.gateway import InvokeContext
from gov_harness.models import (
    ApprovalStatus,
    AuditKind,
    Autonomy,
    CallResult,
    CallStatus,
    Clearance,
    Decision,
    ErrorKind,
    Subject,
    TaskStatus,
    Verdict,
    content_digest,
)
from gov_harness.policy import apply_autonomy
from gov_harness.trajectory import read_trajectory

from .auth import CLEARANCE_RANK, Principal, authenticate, dev_subject_enabled, load_keys
from authz.identity import IdentityProvider, build_provider
from .errors import ApiError, error_payload
from .routing import FailoverRouter, ModelRouter
from .scenarios import DEFERRED_APPROVAL_PATHS, ScenarioOptions, attach_scenario_api
from .store import ApiStore

try:  # T31：租户级预算账本（观测侧，纯标准库 + PyYAML）
    from obs.cost import BudgetLedger, BudgetLimits
except ImportError:  # pragma: no cover - 仅在 sys.path 未含 harness-v1 时兜底
    import sys as _sys

    _sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from obs.cost import BudgetLedger, BudgetLimits

API_DIR = Path(__file__).resolve().parent
DEFAULT_OPENAPI_OUT = API_DIR / "openapi.json"
SCENARIOS = ("policy_qa", "doc_draft", "minutes", "proofread", "extraction")
DEFAULT_BUDGET = {"max_tokens": 20000, "max_cost": 0.5, "max_steps": 30}




SSE_EVENT_BY_KIND: dict[str, str] = {
    AuditKind.DECISION_MADE.value: "tool.call",
    AuditKind.TOOL_EXECUTED.value: "tool.result",
    AuditKind.TOOL_FAILED.value: "tool.result",
    AuditKind.VERIFY_FAILED.value: "tool.result",
    AuditKind.COMPENSATION_APPLIED.value: "tool.result",
    AuditKind.APPROVAL_REQUESTED.value: "approval.requested",
    AuditKind.APPROVAL_RESOLVED.value: "approval.resolved",
}


# ---------------------------------------------------------------------------
# 响应映射
# ---------------------------------------------------------------------------
def _result_payload(result: CallResult) -> dict[str, Any]:
    return {
        "tool_call_id": result.tool_call_id,
        "ok": result.ok,
        "verdict": result.verdict.value,
        "output": result.output,
        "digest": result.digest,
        "dedup_hit": result.dedup_hit,
        "tokens": result.tokens,
        "latency_ms": result.latency_ms,
        "approval_id": result.approval_id,
        "blocked": result.blocked,
        "reason": result.reason,
        "attempts": result.attempts,
    }


def _raise_for_result(result: CallResult) -> None:
    """把网关结果映射成 08 §3 的错误码（成功不在这里处理）。"""
    if result.ok:
        return
    reason = result.reason or ""
    if reason.startswith("idempotency_conflict"):
        raise ApiError("idempotency_conflict", reason, {"reason": reason})
    if result.blocked:
        raise ApiError(
            "state_conflict",
            reason or "task blocked",
            {"blocked": True, "reason": reason, "tool_call_id": result.tool_call_id},
        )
    if result.verdict is Verdict.DENY:
        rule, _, why = reason.partition(":")
        raise ApiError(
            "policy_denied",
            why or reason or "denied by policy",
            {"matched_rule": rule or None, "reason": reason},
        )
    kind = result.error_kind
    if kind in (ErrorKind.TIMEOUT, ErrorKind.RETRYABLE):
        raise ApiError("tool_timeout", reason or "tool timed out", {"retryable": True})
    if kind is ErrorKind.UPSTREAM_UNAVAILABLE:
        raise ApiError("upstream_unavailable", reason or "upstream unavailable")
    if kind is ErrorKind.NEEDS_HUMAN:
        raise ApiError("state_conflict", reason or "needs human", {"escalate_to": "human"})
    if kind is ErrorKind.NON_RETRYABLE:
        raise ApiError("schema_invalid", reason or "non-retryable tool error")
    raise ApiError("internal", reason or "unknown tool failure")


def _decision_error(decision: Decision) -> ApiError:
    """`_validate` 的拒绝 → 08 错误码。"""
    reason = decision.reason
    if reason.startswith("invalid_args"):
        return ApiError("schema_invalid", "tool arguments do not match schema", {"reason": reason})
    if reason.startswith("clearance_insufficient"):
        return ApiError("clearance_exceeded", "subject clearance below tool requirement", {"reason": reason})
    if reason.startswith("egress"):
        return ApiError("policy_denied", "egress declaration rejected", {"reason": reason, "matched_rule": decision.matched_rule})
    return ApiError("policy_denied", reason, {"reason": reason, "matched_rule": decision.matched_rule})


def _api_task_status(store_status: str | None, pending: int) -> str:
    if pending:
        return "pending_approval"
    return {
        TaskStatus.RUNNING.value: "running",
        TaskStatus.BLOCKED.value: "blocked",
        TaskStatus.COMPLETED.value: "done",
    }.get(store_status or "", "running")


def _iso(dt: Any) -> str:
    return dt.isoformat() if hasattr(dt, "isoformat") else str(dt)


# ---------------------------------------------------------------------------
# 应用工厂
# ---------------------------------------------------------------------------
@dataclass
class AppState:
    rt: Runtime
    api: ApiStore
    keys: dict[str, Mapping[str, Any]]
    dev_subject: bool
    router: ModelRouter
    #: T34：凭据 → Principal 的 Provider（static / hmac）；`oidc` 在启动期报错
    auth_provider: IdentityProvider | None = None
    # T31：租户级预算。`None` = 未配置预算（不限制，保持既有行为）。
    budget: BudgetLedger | None = None
    budget_limits: BudgetLimits | None = None
    # C3：业务闭环场景层（懒初始化；只有请求 /v1/scenarios/** 时才建 review.db）
    scenarios: Any = None


def create_app(
    runtime: Runtime,
    *,
    api_keys: Mapping[str, Mapping[str, Any]] | None = None,
    dev_subject: bool | None = None,
    api_db_path: str | Path | None = None,
    models_path: str | Path | None = None,
    router: ModelRouter | None = None,
    openapi_out: str | Path | None = DEFAULT_OPENAPI_OUT,
    budget_ledger: BudgetLedger | None = None,
    budget_limits_path: str | Path | None = None,
    budget_db_path: str | Path | None = None,
    auth_mode: str | None = None,
    hmac_secret: str | None = None,
    auth_issuer: str | None = None,
    auth_audience: str | None = None,
    auth_leeway_s: int = 0,
    oidc_config: Any | None = None,
    scenario_options: ScenarioOptions | None = None,
) -> FastAPI:
    """建 ASGI 应用。测试用 `TestClient(create_app(rt))`，**不启端口**。

    预算（T31）：
    - 显式传 `budget_ledger` 优先；否则只有配置了 `budget_limits_path`（或环境变量
      `GOV_BUDGET_LIMITS`）时才建账本 —— **默认不限制**，既有 12 个端点语义不变。

    身份（T34 / P1-02）：
    - `auth_mode` 缺省读 `GOV_AUTH_MODE`，再缺省 `static`（与 M6 行为一致）；
    - `hmac` 模式必须给 `hmac_secret`（或 `GOV_AUTH_HMAC_SECRET`），否则启动失败；
    - `oidc` 模式用 `oidc_config`（`authz.oidc.OIDCConfig`）或 `GOV_OIDC_*` 环境变量，
      启动期完成 discovery；缺配置/连不上 → **启动期 `ValueError`**（fail-closed）。
    """
    limits_path = (
        budget_limits_path
        if budget_limits_path is not None
        else os.environ.get("GOV_BUDGET_LIMITS")
    )
    limits = BudgetLimits.from_path(limits_path) if limits_path else BudgetLimits.empty()
    ledger = budget_ledger
    if ledger is None and limits.limited:
        ledger = BudgetLedger(budget_db_path or (runtime.root / "budget.db"), limits)

    keys = dict(api_keys if api_keys is not None else load_keys(os.environ.get("GOV_API_KEYS")))
    auth_provider = build_provider(
        keys,
        mode=auth_mode,
        hmac_secret=hmac_secret,
        issuer=auth_issuer,
        audience=auth_audience,
        leeway_s=auth_leeway_s,
        oidc_config=oidc_config,
    )

    state = AppState(
        rt=runtime,
        api=ApiStore(api_db_path or (runtime.root / "api.db")),
        keys=keys,
        dev_subject=dev_subject_enabled(dev_subject),
        router=router or FailoverRouter.from_path(models_path),
        auth_provider=auth_provider,
        budget=ledger,
        budget_limits=limits,
    )

    app = FastAPI(
        title="gov-harness API",
        version="m6-b/v1",
        description="政务 Agent Harness 对外 API v0（契约见 harness-v1/08-对外API与多模型适配.md）",
    )
    app.state.gov = state

    # -- 请求 id ---------------------------------------------------------
    @app.middleware("http")
    async def _request_id(request: Request, call_next: Callable[[Request], Any]) -> Any:
        rid = request.headers.get("X-Request-Id") or f"req-{uuid.uuid4().hex[:12]}"
        request.state.request_id = rid
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        # T34：让调用方看出这条请求是按哪种身份解析的（static/hmac/dev）
        mode = getattr(request.state, "auth_mode", None)
        if mode:
            response.headers["X-Auth-Mode"] = str(mode)
        return response

    def _rid(request: Request) -> str:
        return getattr(request.state, "request_id", "req-unknown")

    # -- 统一错误体 ------------------------------------------------------
    @app.exception_handler(ApiError)
    async def _on_api_error(request: Request, exc: ApiError) -> JSONResponse:
        rid = _rid(request)
        return JSONResponse(
            status_code=int(exc.status or 500),
            content=exc.body(rid),
            headers={"X-Request-Id": rid},
        )

    @app.exception_handler(RequestValidationError)
    async def _on_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        rid = _rid(request)
        return JSONResponse(
            status_code=422,
            content=error_payload(
                "schema_invalid",
                "request does not match the API contract",
                rid,
                {"errors": [str(e.get("msg")) for e in exc.errors()][:10]},
            ),
            headers={"X-Request-Id": rid},
        )

    @app.exception_handler(Exception)
    async def _on_unexpected(request: Request, exc: Exception) -> JSONResponse:
        rid = _rid(request)
        return JSONResponse(
            status_code=500,
            content=error_payload("internal", f"unexpected error: {type(exc).__name__}", rid),
            headers={"X-Request-Id": rid},
        )

    # -- 鉴权 -----------------------------------------------------------
    def _principal(request: Request) -> Principal:
        principal = authenticate(
            authorization=request.headers.get("Authorization"),
            dev_subject_header=request.headers.get("X-Subject-JSON"),
            keys=app.state.gov.keys,
            dev_subject=app.state.gov.dev_subject,
            provider=app.state.gov.auth_provider,
        )
        request.state.auth_mode = principal.auth_method
        return principal

    async def _json_body(request: Request) -> dict[str, Any]:
        try:
            data = await request.json()
        except Exception as exc:  # noqa: BLE001 - 任何解析失败都算 invalid_request
            raise ApiError("invalid_request", "request body must be valid JSON") from exc
        if not isinstance(data, dict):
            raise ApiError("invalid_request", "request body must be a JSON object")
        return data

    def _require_task(task_id: str, principal: Principal, *, need_body: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
        row = app.state.gov.rt.store.get_task(task_id)
        meta = app.state.gov.api.task_meta_get(task_id)
        if row is None or meta is None:
            # 不存在与不可见不区分，防枚举（08 §3）
            raise ApiError("not_found", "task not found")
        # P1-02：租户隔离由身份注入贯通到每一个读路径（跨租户一律按"不存在"处理，
        # 避免用 403/404 的差异枚举别的租户的任务；admin 也不跨任务读，跨租户只走
        # 显式的 /v1/usage 管理查询）。
        if str(row.get("tenant_id") or "default") != principal.subject.tenant_id:
            raise ApiError("not_found", "task not found")
        task_rank = CLEARANCE_RANK[str(meta["clearance"])]
        if principal.clearance_rank < task_rank and need_body:
            raise ApiError(
                "clearance_exceeded",
                "task clearance above token clearance",
                {"task_clearance": meta["clearance"]},
            )
        return row, meta

    def _ctx(meta: Mapping[str, Any], principal: Principal, step: int) -> InvokeContext:
        return InvokeContext(
            task_id=str(meta["task_id"]),
            step=step,
            session_id=str(meta["session_id"]),
            subject=principal.subject,
            autonomy=Autonomy(str(meta["autonomy"])),
            model_id=str(meta.get("served_by") or app.state.gov.router.active().id),
            prompt_fingerprint=content_digest({"surface": "api/v1"}),
            trace_id=str(meta["trace_id"]),
            approver=None,
        )

    # -- 预算（T31） ------------------------------------------------------
    def _budget_precheck(principal: Principal) -> dict[str, str]:
        """租户级日预算：block → 429 `budget_exhausted`；warn → 响应头。

        没有配置预算时返回空头（既有行为不变）。
        """
        ledger = app.state.gov.budget
        if ledger is None:
            return {}
        snap = ledger.check(principal.subject.tenant_id)
        if snap["status"] == "block":
            raise ApiError(
                "budget_exhausted",
                "tenant daily budget exhausted",
                {
                    "scope": "tenant",
                    "tenant": snap["tenant"],
                    "tokens": snap["tokens"],
                    "cost": snap["cost"],
                    "limit": snap["limit"],
                    "ratio": snap["ratio"],
                    "reasons": snap["reasons"],
                },
            )
        if snap["status"] == "warn":
            return {"X-Budget-Warning": f"{snap['ratio']:.3f}"}
        return {}

    def _budget_charge(principal: Principal, tokens: int, *, source: str) -> None:
        ledger = app.state.gov.budget
        if ledger is None:
            return
        # TrajectoryRecord/CallResult 只有 tokens 总数 → 按 output 计（保守）
        ledger.charge(
            principal.subject.tenant_id,
            tokens_in=0,
            tokens_out=max(int(tokens or 0), 0),
            cost=0.0,
            source=source,
        )

    def _task_tokens(task_id: str) -> int:
        """任务已消耗 token：从轨迹读（`tool_calls` 表不暴露 tokens 列）。

        轨迹是网关自己落盘的事实源；文件不存在/解析失败时返回 0（fail-open 只影响
        "任务级"预算判定，租户级预算仍由账本独立裁决）。
        """
        try:
            rows = read_trajectory(app.state.gov.rt.root / "trajectory.jsonl", task_id=task_id)
        except Exception:  # noqa: BLE001 - 轨迹异常不应让请求 500
            return 0
        return sum(int(r.get("tokens") or 0) for r in rows)

    # -- 路由 -----------------------------------------------------------
    @app.get("/v1/healthz")
    def healthz() -> dict[str, Any]:
        rt = app.state.gov.rt
        router = app.state.gov.router
        active = router.active()
        models = router.available()
        return {
            "status": "ok",
            "version": "m6-c/v1",
            "policy_fingerprint": rt.policy.fingerprint,
            "model": active.id,
            "router": {
                "mode": getattr(router, "mode", "single"),
                "ready": bool(models),
                "active": active.id,
                "models": len(models),
                "models_config_fingerprint": getattr(router, "config_fingerprint", None),
            },
            "tools": len(rt.registry.names()),
            "engine": "unknown",  # 引擎健康由 DSH/vLLM 侧负责；API 不做二次探测
        }

    @app.get("/v1/models")
    def list_models(request: Request) -> dict[str, Any]:
        _principal(request)
        router = app.state.gov.router
        breaker = router.breaker_state() if isinstance(router, FailoverRouter) else {}
        items: list[dict[str, Any]] = []
        for entry in router.available():
            item = entry.to_dict()
            item["breaker"] = breaker.get(entry.id)
            items.append(item)
        return {
            "models": items,
            "active": router.active().id,
            "config_fingerprint": getattr(router, "config_fingerprint", None),
        }

    # -- 用量与预算（T31） ------------------------------------------------
    @app.get("/v1/usage")
    def usage(request: Request, tenant: str | None = None) -> dict[str, Any]:
        """返回租户当日用量与预算状态。

        - 默认查自己的租户；跨租户查询需要 `admin` 角色（否则 403）。
        - 未配置预算时 `limited=false`，其余字段照常返回（便于观测用量）。
        """
        principal = _principal(request)
        target = tenant or principal.subject.tenant_id
        if target != principal.subject.tenant_id and not principal.has_any_role(["admin"]):
            raise ApiError(
                "policy_denied",
                "cross-tenant usage requires admin role",
                {"tenant": target},
            )
        ledger = app.state.gov.budget
        if ledger is None:
            return {
                "tenant": target,
                "limited": False,
                "tokens": 0,
                "cost": 0.0,
                "charges": 0,
                "status": "allow",
                "ratio": 0.0,
                "reasons": ["no_budget_configured"],
            }
        snap = ledger.check(target)
        snap["warn_at"] = snap["limit"]["warn_at"]
        return snap

    @app.post("/v1/tasks", status_code=201)
    async def create_task(request: Request) -> JSONResponse:
        principal = _principal(request)
        idem_key = request.headers.get("Idempotency-Key")
        if not idem_key:
            raise ApiError("invalid_request", "Idempotency-Key header is required for POST /v1/tasks")
        body = await _json_body(request)
        digest = content_digest(body)

        existing = app.state.gov.api.idempotency_get("tasks", idem_key)
        if existing is not None:
            if existing["body_digest"] != digest:
                raise ApiError(
                    "idempotency_conflict",
                    "same Idempotency-Key with different body",
                    {"key": idem_key, "resource_id": existing.get("resource_id")},
                )
            payload = json.loads(existing["response_json"])
            return JSONResponse(status_code=200, content=payload, headers={"Idempotent-Replay": "true"})

        scenario = str(body.get("scenario") or "policy_qa")
        if scenario not in SCENARIOS:
            raise ApiError("invalid_request", f"unknown scenario: {scenario}", {"allowed": list(SCENARIOS)})
        autonomy_raw = body.get("autonomy_level")
        autonomy = Autonomy(str(autonomy_raw)) if autonomy_raw else app.state.gov.rt.policy.autonomy_default
        budget_raw = body.get("budget") or {}
        if not isinstance(budget_raw, dict):
            raise ApiError("invalid_request", "budget must be an object")
        budget = dict(DEFAULT_BUDGET)
        for key in DEFAULT_BUDGET:
            if key in budget_raw:
                try:
                    budget[key] = float(budget_raw[key]) if key != "max_steps" else int(budget_raw[key])
                except (TypeError, ValueError) as exc:
                    raise ApiError("invalid_request", f"budget.{key} must be numeric") from exc
        if int(budget["max_steps"]) <= 0:
            raise ApiError("invalid_request", "budget.max_steps must be > 0")

        # -- 模型选择（M6-c）---------------------------------------------
        # 显式 `model` 优先；密级不够由 router 抛 403（fail-closed，不静默换模型）；
        # 无候选 → 503 model_unavailable。选中的模型写入任务元数据（served_by）。
        requested_model = body.get("model")
        if requested_model is not None and not isinstance(requested_model, str):
            raise ApiError("invalid_request", "model must be a string")
        router = app.state.gov.router
        candidates = router.eligible(principal.subject.clearance.value, requested_model)
        if not candidates:
            raise ApiError(
                "model_unavailable",
                "no model satisfies the request clearance",
                {"reason": "no_eligible_model", "clearance": principal.subject.clearance.value},
            )
        served_by = candidates[0].id
        models_config = getattr(router, "config_fingerprint", None)

        rt = app.state.gov.rt
        task_id = rt.ids.new("task")
        session_id = str(body.get("session_id") or f"sess-{task_id}")
        trace_id = f"tr-{task_id}"
        rt.store.create_task(task_id, principal.subject.tenant_id, principal.subject.user_id)
        app.state.gov.api.task_meta_put(
            task_id,
            scenario=scenario,
            autonomy=autonomy.value,
            budget=budget,
            session_id=session_id,
            trace_id=trace_id,
            clearance=principal.subject.clearance.value,
            served_by=served_by,
            models_config=models_config,
        )
        payload = {
            "id": task_id,
            "session_id": session_id,
            "scenario": scenario,
            "status": "running",
            "autonomy_level": autonomy.value,
            "budget": budget,
            "trace_id": trace_id,
            "model": served_by,
            "fingerprints": {
                "model": served_by,
                "models_config": models_config,
                "policy": rt.policy.fingerprint,
                "tools": content_digest({"tools": list(rt.registry.names())}),
                "prompt": content_digest({"surface": "api/v1"}),
            },
        }
        app.state.gov.api.idempotency_put("tasks", idem_key, digest, task_id, payload)
        return JSONResponse(status_code=201, content=payload)

    @app.get("/v1/tasks/{task_id}")
    def get_task(task_id: str, request: Request) -> dict[str, Any]:
        principal = _principal(request)
        row, meta = _require_task(task_id, principal, need_body=False)
        masked = principal.clearance_rank < CLEARANCE_RANK[str(meta["clearance"])]
        calls = app.state.gov.rt.store.list_tool_calls(task_id=task_id)
        pending = app.state.gov.api.pending_for_task(task_id, status="pending")
        status = _api_task_status(row.get("status"), len(pending))
        payload: dict[str, Any] = {
            "id": task_id,
            "session_id": meta["session_id"],
            "scenario": meta["scenario"],
            "status": status,
            "trace_id": meta["trace_id"],
            "masked": masked,
            "fingerprints": {
                "model": meta.get("served_by") or app.state.gov.router.active().id,
                "models_config": meta.get("models_config"),
                "policy": app.state.gov.rt.policy.fingerprint,
            },
        }
        if masked:
            return payload
        payload.update(
            {
                "autonomy_level": meta["autonomy"],
                "budget": meta["budget"],
                "blocked_reason": None if status != "blocked" else "policy_or_verification_blocked",
                "result": None,  # 本版任务结果由客户端从工具调用结果聚合
                "counts": {
                    "tool_calls": len(calls),
                    "pending_approvals": len(pending),
                },
            }
        )
        return payload

    @app.post("/v1/tasks/{task_id}/tool-calls")
    async def invoke_tool(task_id: str, request: Request) -> JSONResponse:
        principal = _principal(request)
        _, meta = _require_task(task_id, principal)
        budget_headers = _budget_precheck(principal)
        body = await _json_body(request)
        tool = body.get("tool")
        if not isinstance(tool, str) or not tool:
            raise ApiError("invalid_request", "tool must be a non-empty string")
        args = body.get("args") or {}
        if not isinstance(args, dict):
            raise ApiError("schema_invalid", "args must be an object")

        rt = app.state.gov.rt
        item = rt.registry.get(tool)
        if item is None:
            raise ApiError("not_found", f"tool not found: {tool}")
        spec, _adapter = item

        used = len(rt.store.list_tool_calls(task_id=task_id))
        max_steps = int(meta["budget"].get("max_steps") or 30)
        if used >= max_steps:
            raise ApiError(
                "budget_exhausted",
                "task step budget exhausted",
                {"used_steps": used, "max_steps": max_steps},
            )
        max_tokens = int(meta["budget"].get("max_tokens") or 0)
        if max_tokens:
            used_tokens = _task_tokens(task_id)
            if used_tokens >= max_tokens:
                raise ApiError(
                    "budget_exhausted",
                    "task token budget exhausted",
                    {"scope": "task", "used_tokens": used_tokens, "max_tokens": max_tokens},
                )
        step = int(body.get("step") or (used + 1))
        ctx = _ctx(meta, principal, step)

        # 与网关同一语义的公开预检（M6-b：不再调用私有的 `_validate`）。
        invalid = rt.gateway.validate_call(tool, args, ctx)
        if invalid is not None:
            raise _decision_error(invalid)
        autonomy = ctx.autonomy or rt.policy.autonomy_default
        decision = apply_autonomy(rt.policy.decide(principal.subject, spec, args), spec, autonomy)

        if decision.verdict is Verdict.REQUIRE_APPROVAL:
            call_id = rt.ids.new("tc")
            args_digest = content_digest(dict(args))
            rt.store.record_tool_call(
                call_id,
                task_id=task_id,
                step=step,
                tool=spec.name,
                args_digest=args_digest,
                verdict=Verdict.REQUIRE_APPROVAL,
                status=CallStatus.PENDING,
            )
            # 202 时也留决策审计：否则"为什么要求审批"在链上没有记录（M6-b）。
            rt.audit.append(
                AuditKind.DECISION_MADE,
                task_id=task_id,
                tool=spec.name,
                verdict=decision.verdict.value,
                reason=decision.reason,
                matched_rule=decision.matched_rule,
                policy_fingerprint=decision.policy_fingerprint,
                tenant_id=principal.subject.tenant_id,
                args_digest=args_digest,
                subject=principal.subject.to_dict(),
            )
            approval_id = rt.ids.new("ap")
            rt.store.create_approval(
                approval_id,
                tool_call_id=call_id,
                requester=principal.subject.user_id,
                args_digest=args_digest,
            )
            rt.audit.append(
                AuditKind.APPROVAL_REQUESTED,
                task_id=task_id,
                tool=spec.name,
                approval_id=approval_id,
                tool_call_id=call_id,
                args_digest=args_digest,
                requester=principal.subject.user_id,
                required_role=decision.required_role,
            )
            app.state.gov.api.pending_put(
                approval_id,
                task_id=task_id,
                step=step,
                session_id=str(meta["session_id"]),
                tool=spec.name,
                args=args,
                subject=principal.subject.to_dict(),
                autonomy=autonomy.value,
                required_role=decision.required_role,
                call_id=call_id,
            )
            return JSONResponse(
                status_code=202,
                content={
                    "status": "pending_approval",
                    "approval_id": approval_id,
                    "tool_call_id": call_id,
                    "task_id": task_id,
                    "required_role": decision.required_role,
                    "matched_rule": decision.matched_rule,
                },
            )

        result = rt.gateway.invoke(tool, args, ctx)
        _raise_for_result(result)
        _budget_charge(principal, result.tokens, source="api/tool-call")
        return JSONResponse(
            status_code=200,
            content=_result_payload(result),
            headers=budget_headers or None,
        )

    @app.post("/v1/approvals/{approval_id}/decide")
    async def decide_approval(approval_id: str, request: Request) -> JSONResponse:
        principal = _principal(request)
        rt = app.state.gov.rt
        approval = rt.store.get_approval(approval_id)
        pending = app.state.gov.api.pending_get(approval_id)
        if approval is None or pending is None:
            raise ApiError("not_found", "approval not found")
        # T31：审批执行前再查一次租户预算（防止等待审批期间预算被别处耗尽）
        budget_headers = _budget_precheck(principal)
        if approval.get("status") != ApprovalStatus.PENDING.value:
            raise ApiError(
                "state_conflict",
                "approval already decided",
                {"status": approval.get("status")},
            )
        required_role = pending.get("required_role")
        if required_role and not principal.has_any_role([str(required_role), "admin"]):
            raise ApiError(
                "policy_denied",
                "approver lacks the required role",
                {"required_role": required_role},
            )

        body = await _json_body(request)
        decision = str(body.get("decision") or "")
        if decision not in ("approve", "reject"):
            raise ApiError("invalid_request", "decision must be 'approve' or 'reject'")
        reason = body.get("reason")
        if reason is not None and not isinstance(reason, str):
            raise ApiError("invalid_request", "reason must be a string")

        task_id = str(pending["task_id"])
        try:
            if decision == "reject":
                rt.store.resolve_approval(
                    approval_id,
                    ApprovalStatus.REJECTED,
                    approver=principal.subject.user_id,
                    reason=reason,
                    decided_at=rt.clock.now(),
                )
                rt.audit.append(
                    AuditKind.APPROVAL_RESOLVED,
                    task_id=task_id,
                    tool=str(pending["tool"]),
                    approval_id=approval_id,
                    status=ApprovalStatus.REJECTED.value,
                    approver=principal.subject.user_id,
                    decided_at=_iso(rt.clock.now()),
                    reason=reason,
                )
                rt.store.update_tool_call(str(pending["call_id"]), status=CallStatus.DENIED, ended_at=rt.clock.now())
                app.state.gov.api.pending_update_status(approval_id, "rejected")
                return JSONResponse(
                    status_code=200,
                    content={"approval_id": approval_id, "status": "rejected", "executed": False},
                )

            rt.store.resolve_approval(
                approval_id,
                ApprovalStatus.APPROVED,
                approver=principal.subject.user_id,
                reason=reason,
                decided_at=rt.clock.now(),
            )
            rt.audit.append(
                AuditKind.APPROVAL_RESOLVED,
                task_id=task_id,
                tool=str(pending["tool"]),
                approval_id=approval_id,
                status=ApprovalStatus.APPROVED.value,
                approver=principal.subject.user_id,
                decided_at=_iso(rt.clock.now()),
                reason=reason,
            )
        except RuntimeError as exc:  # 并发/重复决策
            raise ApiError("state_conflict", str(exc)) from exc

        subject_raw = pending["subject"]
        subject = Subject(
            user_id=str(subject_raw["user_id"]),
            tenant_id=str(subject_raw.get("tenant_id") or "default"),
            roles=frozenset(subject_raw.get("roles") or ()),
            clearance=Clearance(str(subject_raw.get("clearance") or "internal")),
        )
        ctx = InvokeContext(
            task_id=task_id,
            step=int(pending["step"]),
            session_id=str(pending["session_id"]),
            subject=subject,
            # M6-b：审批已由人完成，改用网关的 `pre_approved` 执行位——
            # 不再靠「审计下自治 + 包装策略」拼出放行，决策链保持为「同一个策略」。
            autonomy=Autonomy(str(pending["autonomy"])),
            model_id=app.state.gov.router.active().id,
            prompt_fingerprint=content_digest({"surface": "api/v1"}),
            trace_id=f"tr-{task_id}",
            approver=None,
        )
        # 复用 202 时那条占位调用行：一次调用一行（M6-b）。
        result = rt.gateway.invoke(
            str(pending["tool"]),
            dict(pending["args"]),
            ctx,
            pre_approved=True,
            call_id=str(pending["call_id"]),
            approval_id=approval_id,
        )
        _raise_for_result(result)
        _budget_charge(principal, result.tokens, source="api/approval-execute")
        app.state.gov.api.pending_update_status(approval_id, "approved")
        return JSONResponse(
            status_code=200,
            content={
                "approval_id": approval_id,
                "status": "approved",
                "executed": True,
                "result": _result_payload(result),
            },
            headers=budget_headers or None,
        )

    # -- 人工裁决通道（E193：L2 `require_approval` 挂起 → 人工裁决 → 回填）----
    @app.post("/v1/approvals/deferred")
    async def create_deferred_approval(request: Request) -> JSONResponse:
        """DSH L2 审批插件登记一次挂起的 `require_approval` 调用（**不执行**该调用）。

        只落"待人工裁决"记录，真正的执行仍由 DSH 侧在 `allowed-once` 回填后发生，
        因此这里没有可重放的参数，也不存在"审批台代执行"的越权路径。
        """
        principal = _principal(request)
        body = await _json_body(request)
        tool = str(body.get("tool") or "").strip()
        if not tool:
            raise ApiError("invalid_request", "tool is required")
        rt = app.state.gov.rt
        raw_subject = body.get("subject")
        subject: dict[str, Any] = (
            dict(raw_subject) if isinstance(raw_subject, Mapping) else principal.to_dict()
        )
        approval_id = rt.ids.new("ap")
        app.state.gov.api.defer_put(
            approval_id,
            tool=tool,
            subject=subject,
            args_digest=(
                str(body.get("args_digest")) if body.get("args_digest") else None
            ),
            rule=str(body.get("rule")) if body.get("rule") else None,
            required_role=str(body.get("required_role") or "reviewer"),
            session_id=str(body.get("session_id") or "") or None,
            call_id=str(body.get("call_id") or "") or None,
            requester=str(subject.get("user_id") or principal.subject.user_id),
        )
        rt.audit.append(
            AuditKind.APPROVAL_REQUESTED,
            task_id=str(body.get("session_id") or "(gateway)"),
            tool=tool,
            tool_call_id=str(body.get("call_id") or approval_id),
            required_role=str(body.get("required_role") or "reviewer"),
            approval_id=approval_id,
            status=ApprovalStatus.PENDING.value,
            requester=principal.subject.user_id,
            args_digest=body.get("args_digest"),
            rule=body.get("rule"),
            channel="l2_deferred",
        )
        return JSONResponse(
            status_code=201,
            content={"approval_id": approval_id, "status": "pending", "channel": "l2_deferred"},
        )

    @app.get("/v1/approvals/deferred")
    def list_deferred_approvals(
        request: Request,
        status: str = "pending",
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """审批台：挂起中的网关审批（reviewer/admin 可见）。"""
        principal = _principal(request)
        if not principal.has_any_role(["reviewer", "admin"]):
            raise ApiError("policy_denied", "deferred queue requires reviewer or admin role")
        if status not in ("pending", "approved", "rejected", "expired"):
            raise ApiError("invalid_request", f"unsupported status: {status}")
        try:
            limit_i, offset_i = int(limit), int(offset)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_request", "limit/offset must be integers") from exc
        if not (1 <= limit_i <= 100) or offset_i < 0:
            raise ApiError("invalid_request", "limit must be 1..100 and offset >= 0")
        items = app.state.gov.api.defer_list(status=status, limit=limit_i, offset=offset_i)
        return {
            "status": status,
            "count": len(items),
            "items": items,
            "me": principal.to_dict(),
        }

    @app.get("/v1/approvals/deferred/{approval_id}")
    def get_deferred_approval(approval_id: str, request: Request) -> dict[str, Any]:
        """轮询单条挂起审批（L2 插件用业务服务账号读；不返回任何调用参数）。"""
        principal = _principal(request)
        row = app.state.gov.api.defer_get(approval_id)
        if row is None or str(row.get("channel") or "") != "l2_deferred":
            raise ApiError("not_found", "deferred approval not found")
        requester = str(row.get("requester") or "")
        if (
            not principal.has_any_role(["reviewer", "admin"])
            and principal.subject.user_id != requester
        ):
            raise ApiError("policy_denied", "not your deferred approval")
        return {
            "approval_id": row["approval_id"],
            "status": row["status"],
            "tool": row["tool"],
            "rule": row.get("rule"),
            "required_role": row.get("required_role"),
            "args_digest": row.get("args_digest"),
            "session_id": row.get("session_id"),
            "call_id": row.get("call_id"),
            "requester": row.get("requester"),
            "approver": row.get("approver"),
            "decided_at": row.get("decided_at"),
            "reason": row.get("reason"),
            "created_at": row.get("created_at"),
        }

    @app.post("/v1/approvals/deferred/{approval_id}/decide")
    async def decide_deferred_approval(approval_id: str, request: Request) -> dict[str, Any]:
        """人工裁决：approve / reject。不回放执行（执行由 DSH 侧回填后发生）。"""
        principal = _principal(request)
        if not principal.has_any_role(["reviewer", "admin"]):
            raise ApiError("policy_denied", "approval decision requires reviewer or admin role")
        body = await _json_body(request)
        decision = str(body.get("decision") or "").strip().lower()
        if decision not in ("approve", "reject"):
            raise ApiError("invalid_request", "decision must be approve or reject")
        rt = app.state.gov.rt
        row = app.state.gov.api.defer_get(approval_id)
        if row is None or str(row.get("channel") or "") != "l2_deferred":
            raise ApiError("not_found", "deferred approval not found")
        if str(row.get("status")) != "pending":
            raise ApiError(
                "state_conflict", "deferred approval already decided", {"status": row.get("status")}
            )
        requester = str(row.get("requester") or "")
        if requester and requester == principal.subject.user_id:
            raise ApiError(
                "policy_denied",
                "requester cannot decide their own approval",
                {"requester": requester},
            )
        status = "approved" if decision == "approve" else "rejected"
        reason = str(body.get("reason") or "") or ("human_approved" if decision == "approve" else "human_rejected")
        updated = app.state.gov.api.defer_decide(
            approval_id,
            status=status,
            approver=principal.subject.user_id,
            reason=reason,
        )
        if not updated:
            raise ApiError("state_conflict", "deferred approval already decided")
        decided_at = rt.clock.now()
        rt.audit.append(
            AuditKind.APPROVAL_RESOLVED,
            task_id=str(row.get("session_id") or "(gateway)"),
            tool=str(row.get("tool") or ""),
            tool_call_id=str(row.get("call_id") or approval_id),
            required_role=str(row.get("required_role") or "reviewer"),
            approval_id=approval_id,
            status=status,
            approver=principal.subject.user_id,
            decided_at=decided_at.isoformat(),
            reason=reason,
            channel="l2_deferred",
        )
        return {
            "approval_id": approval_id,
            "status": status,
            "approver": principal.subject.user_id,
            "decided_at": decided_at.isoformat(),
            "executed": False,
            "note": "执行由 DSH 侧在 allowed-once 回填后发生；审批台不代执行",
        }

    # -- 审批队列（M6-b） -------------------------------------------------
    @app.get("/v1/approvals")
    def list_approvals(
        request: Request,
        status: str = "pending",
        limit: int = 20,
        offset: int = 0,
    ) -> dict[str, Any]:
        """待办/已办审批队列。按 approver 的角色过滤；非审批角色 403。"""
        principal = _principal(request)
        if status not in ("pending", "approved", "rejected", "cancelled", "expired"):
            raise ApiError("invalid_request", f"unsupported approval status: {status}")
        if not principal.has_any_role(["reviewer", "admin"]):
            raise ApiError("policy_denied", "approval queue requires reviewer or admin role")
        try:
            limit_i, offset_i = int(limit), int(offset)
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_request", "limit/offset must be integers") from exc
        if not (1 <= limit_i <= 100) or offset_i < 0:
            raise ApiError("invalid_request", "limit must be 1..100 and offset >= 0")
        rt = app.state.gov.rt
        rows = app.state.gov.api.list_pending(status=status, limit=limit_i, offset=offset_i)
        items: list[dict[str, Any]] = []
        for row in rows:
            task = rt.store.get_task(str(row["task_id"]))
            if task is None or task.get("tenant_id") != principal.subject.tenant_id:
                continue
            required = row.get("required_role")
            if required and not principal.has_any_role([str(required), "admin"]):
                continue
            items.append(
                {
                    "approval_id": row["approval_id"],
                    "task_id": row["task_id"],
                    "step": row["step"],
                    "tool": row["tool"],
                    "required_role": required,
                    "status": row["status"],
                    "created_at": row.get("created_at"),
                }
            )
        return {
            "status": status,
            "count": len(items),
            "limit": limit_i,
            "offset": offset_i,
            "items": items,
        }

    # -- 取消未执行调用（M6-b，幂等） --------------------------------------
    @app.post("/v1/tasks/{task_id}/cancel")
    def cancel_task(task_id: str, request: Request) -> dict[str, Any]:
        """取消任务下**尚未执行**的调用。

        - 幂等：重复取消返回 200 且 `cancelled=0`；
        - 已有已决审批或已执行调用 → 409 `state_conflict`；
        - 任务已 blocked/completed → 409。
        """
        principal = _principal(request)
        row, _meta = _require_task(task_id, principal)
        rt = app.state.gov.rt
        task_status = str(row.get("status") or "")
        if task_status in (TaskStatus.BLOCKED.value, TaskStatus.COMPLETED.value):
            raise ApiError("state_conflict", "task already finished", {"status": task_status})
        pending = app.state.gov.api.pending_for_task(task_id, status="pending")
        decided = [
            p
            for p in app.state.gov.api.pending_for_task(task_id)
            if p["status"] in ("approved", "rejected")
        ]
        executed = [
            c
            for c in rt.store.list_tool_calls(task_id=task_id)
            if c["status"] in (CallStatus.COMMITTED.value, CallStatus.EXECUTED.value)
        ]
        if decided or executed:
            raise ApiError(
                "state_conflict",
                "task has decided or executed calls",
                {"decided": len(decided), "executed": len(executed), "pending": len(pending)},
            )
        cancelled = 0
        for p in pending:
            aid = str(p["approval_id"])
            try:
                rt.store.resolve_approval(
                    aid,
                    ApprovalStatus.REJECTED,
                    approver=principal.subject.user_id,
                    reason="cancelled",
                    decided_at=rt.clock.now(),
                )
            except (RuntimeError, KeyError):
                continue
            rt.audit.append(
                AuditKind.APPROVAL_RESOLVED,
                task_id=task_id,
                tool=str(p["tool"]),
                approval_id=aid,
                status=ApprovalStatus.REJECTED.value,
                approver=principal.subject.user_id,
                decided_at=rt.clock.now().isoformat(),
                reason="cancelled",
            )
            try:
                rt.store.update_tool_call(
                    str(p["call_id"]), status=CallStatus.DENIED, ended_at=rt.clock.now()
                )
            except KeyError:  # pragma: no cover - 占位行被外部清理时不阻塞取消
                pass
            app.state.gov.api.pending_update_status(aid, "cancelled")
            cancelled += 1
        return {
            "task_id": task_id,
            "cancelled": cancelled,
            "status": "cancelled" if cancelled else "running",
        }

    # -- SSE 事件流（M6-b） ----------------------------------------------
    @app.get("/v1/tasks/{task_id}/events")
    def task_events(task_id: str, request: Request) -> StreamingResponse:
        """审计事件 → SSE。支持 `Last-Event-ID` 续传；流末 `event: end`。"""
        principal = _principal(request)
        _require_task(task_id, principal)
        raw_last = request.headers.get("Last-Event-ID")
        try:
            last_seq = int(raw_last) if raw_last not in (None, "") else 0
        except (TypeError, ValueError) as exc:
            raise ApiError("invalid_request", "Last-Event-ID must be an integer") from exc
        rt = app.state.gov.rt

        def _iter() -> Iterable[bytes]:
            for event in rt.audit.query(task_id=task_id):
                try:
                    seq = int(event.get("seq") or 0)
                except (TypeError, ValueError):  # pragma: no cover - 审计文件被手工改写
                    seq = 0
                if seq <= last_seq:
                    continue
                name = SSE_EVENT_BY_KIND.get(str(event.get("kind")), "audit")
                payload = json.dumps(event, ensure_ascii=False, sort_keys=True)
                yield f"id: {seq}\nevent: {name}\ndata: {payload}\n\n".encode("utf-8")
            finished = rt.store.get_task(task_id) or {}
            status = str(finished.get("status") or "")
            if status in (TaskStatus.BLOCKED.value, TaskStatus.COMPLETED.value):
                data = json.dumps({"status": status}, ensure_ascii=False)
                yield f"event: task.done\ndata: {data}\n\n".encode("utf-8")
            yield b"event: end\ndata: {}\n\n"

        return StreamingResponse(
            _iter(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/v1/tasks/{task_id}/resume")
    def resume_task(task_id: str, request: Request) -> dict[str, Any]:
        principal = _principal(request)
        _require_task(task_id, principal)
        results = app.state.gov.rt.gateway.resume(task_id)
        return {
            "task_id": task_id,
            "count": len(results),
            "resumed": [_result_payload(r) for r in results],
        }

    @app.get("/v1/tasks/{task_id}/trajectory")
    def get_trajectory(task_id: str, request: Request) -> StreamingResponse:
        principal = _principal(request)
        _require_task(task_id, principal)
        records = read_trajectory(app.state.gov.rt.trajectory.path, task_id=task_id)

        def _iter() -> Iterable[bytes]:
            for rec in records:
                yield (json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")

        return StreamingResponse(_iter(), media_type="text/x-ndjson")

    @app.get("/v1/audit/export")
    def export_audit(request: Request, task_id: str | None = None) -> Response:
        principal = _principal(request)
        rt = app.state.gov.rt
        if task_id:
            _require_task(task_id, principal)
        events = rt.audit.query(task_id=task_id)
        body = "".join(json.dumps(e, ensure_ascii=False, sort_keys=True) + "\n" for e in events)
        filename = f"audit-{task_id}.jsonl" if task_id else "audit.jsonl"
        return Response(
            content=body.encode("utf-8"),
            media_type="application/x-ndjson",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # -- 业务闭环场景 API（C3，加性；既有 13 条 path 语义不变） ----------
    attach_scenario_api(app, state, scenario_options)

    # -- OpenAPI 固化 ----------------------------------------------------
    if openapi_out is not None:
        spec = app.openapi()
        out = Path(openapi_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(spec, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")

    return app


