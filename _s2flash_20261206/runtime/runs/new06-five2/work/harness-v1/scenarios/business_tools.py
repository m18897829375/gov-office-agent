"""业务写工具（D2）：把「写 draft.md + 记 revision」「提交审批」经网关落账。

为什么需要这三个工具
--------------------
MCP 业务面（`mcp/business_server.py`）只发 HTTP，真正的写发生在 API 进程内：
`ScenarioService` 把写动作交给网关的 `validate → decide → claim → execute →
verify → commit`，因此 1 次业务写 = 1 行 `tool_calls` + 1 条 `kind="tool_call"`
轨迹 + 1 对 journal `begin/commit`（E172 的"一调用一行"口径）。

三个工具（只注册写工具；只读工具不过网关）
-------------------------------------------
==========================  ============  ==========================================
工具                         幂等键         读回校验
==========================  ============  ==========================================
`biz.draft.write`           `{task}:{rev}`  产物文件摘要 + revision 的 content_digest
`biz.revision.revise`       `{task}:{rev}`  同上（source 固定 `revised`）
`biz.draft.submit`          `{task}:{rev}:submit`  读回 review 任务 state == pending_review
==========================  ============  ==========================================

为什么 `readback` 与 `execute` 返回同一形状
-------------------------------------------
`gov_harness.fact.ReceiptVerifier` 的口径是"读回内容摘要 == 执行回执摘要"。
因此 `execute` 落盘后**重新从磁盘/SQLite 读一遍**并返回读回形状，`readback`
用同一函数再读一遍：verify 比对的是两份**持久化事实**，而不是工具自报的字段。

读回需要主体
------------
`ReviewService.get_revision()` / `get_task()` 有可见性校验（租户 + 创建人/审核角色），
而 `readback(args)` 不接收 `InvokeContext`，所以适配器在与 `execute` 同一个调用里
记下主体，读回沿用。跨进程崩溃恢复（幂等行 `inflight`）时没有主体快照 → 读回返回
`None` → 网关判"未核实"（fail-closed，不会把未核实的写当成功）。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

from gov_harness.gateway import InvokeContext
from gov_harness.models import (
    Autonomy,
    CallStatus,
    Clearance,
    NetworkDecl,
    Protocol_,
    SideEffect,
    Subject,
    ToolSpec,
    content_digest,
    render_idempotency_key,
)
from review import (
    IllegalTransition,
    ReviewAction,
    ReviewForbidden,
    ReviewState,
    StateConflict,
    allowed_actions,
)

from scenarios.artifacts import FileArtifactAdapter

#: 写 draft.md 的两个工具（同一份产物，不同 source 语义）
TOOL_DRAFT_WRITE = "biz.draft.write"
TOOL_REVISION_REVISE = "biz.revision.revise"
#: 提交审批
TOOL_DRAFT_SUBMIT = "biz.draft.submit"
#: 注册顺序即稳定顺序（测试与文档按它断言）
ALL_TOOLS: tuple[str, ...] = (
    TOOL_DRAFT_WRITE,
    TOOL_DRAFT_SUBMIT,
    TOOL_REVISION_REVISE,
)
DRAFT_TOOLS: tuple[str, ...] = (TOOL_DRAFT_WRITE, TOOL_REVISION_REVISE)
ARTIFACT_NAME = "draft.md"
REVISION_SOURCES: tuple[str, ...] = ("generated", "revised", "manual")

#: 写工具的**状态前置**（B2B）：由服务端按人审状态机裁决，不靠提示词记性。
#: - 新建初稿（`biz.draft.write`）只在 `draft`：`create/open` 之后、提交之前；
#: - 修订（`biz.revision.revise`）只在 `draft` / `rejected`：
#:   `draft --revise--> draft`、`rejected --revise--> draft`；
#: - `pending_review` / `approved` / `final` / `expired` 一律 409，并给出下一步该用什么。
#: 与 `mcp/business_server.py::allowed_tools` 同一口径（那边是模型侧提示，这里是硬约束）。
DRAFT_WRITE_STATES: tuple[str, ...] = ("draft",)
REVISE_STATES: tuple[str, ...] = ("draft", "rejected")

#: 状态 → 下一步提示（409 的 message 直接告诉模型该换什么工具，而不是让它猜）。
_STATE_HINTS: dict[str, str] = {
    "rejected": "修订请用 biz_revision_revise（biz_draft_write 只用于 draft 状态新建初稿）",
    "pending_review": "待人工审批：当前状态不可写；等批准或驳回后再动",
    "approved": "已批准：当前状态不可写；定稿只能由人工 finalize",
    "final": "已定稿：当前状态不可写；要改只能由人起新 revision（新周期）",
    "expired": "审批超时：内容不变请用 biz_draft_submit 重新提交；不要新建初稿或修订",
}

_TASK_ID = {"type": "string", "minLength": 1, "maxLength": 80}
_REVISION = {"type": "integer", "minimum": 1, "maximum": 9999}

_DRAFT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["task_id", "revision", "content"],
    "additionalProperties": False,
    "properties": {
        "task_id": _TASK_ID,
        "request_id": {"type": "string", "maxLength": 80},
        "revision": _REVISION,
        "content": {"type": "string", "minLength": 1, "maxLength": 200000},
        "source": {"type": "string", "enum": list(REVISION_SOURCES)},
        "prompt_version": {"type": "string", "maxLength": 120},
        "prompt_fingerprint": {"type": "string", "maxLength": 120},
        "model": {"type": "string", "maxLength": 60},
        "assemble": {"type": "boolean"},
        "validation": {"type": "object"},
        "output": {"type": "object"},
    },
}

_SUBMIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["task_id", "revision"],
    "additionalProperties": False,
    "properties": {
        "task_id": _TASK_ID,
        "revision": _REVISION,
        "sla_hours": {"type": "number", "exclusiveMinimum": 0, "maximum": 720},
    },
}


class BusinessWriteError(RuntimeError):
    """网关写入/读回失败（业务写没有提交）。"""

    def __init__(self, message: str, result: Any = None) -> None:
        self.result = result
        super().__init__(message)


#: S1/S3 的结构化字段（出现这些键就认定"模型把整段 JSON 当成了 content"）
_STRUCTURED_MARKERS: dict[str, tuple[str, ...]] = {
    "S1": ("answer", "refused", "citations"),
    "S3": ("topics", "decisions", "action_items"),
}

_FENCE_RE = re.compile(r"^```[A-Za-z0-9_-]*\s*\n?(?P<body>.*)\n?```\s*$", re.S)


def _structured_json(text: str, scenario_key: str) -> dict[str, Any] | None:
    """`content` 是不是 S1/S3 的结构化 JSON？是则返回解析后的对象，否则 None。

    只在**同时**满足"整体是 JSON 对象"与"含该场景的结构化键"时才认定，
    避免把正文里恰好出现的 `{` 误判成 JSON。
    """
    markers = _STRUCTURED_MARKERS.get(str(scenario_key or "").upper())
    if not markers:
        return None
    body = str(text or "").strip()
    if not body.startswith("{"):
        fenced = _FENCE_RE.match(body)
        if not fenced:
            return None
        body = fenced.group("body").strip()
        if not body.startswith("{"):
            return None
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not data:
        return None
    if not any(key in data for key in markers):
        return None
    return data


def _spec(name: str, *, schema: Mapping[str, Any], idem: str, version: str = "1.0.0") -> ToolSpec:
    return ToolSpec(
        name=name,
        version=version,
        schema=schema,
        side_effect=SideEffect.WRITE,
        idempotency_key=idem,
        network=NetworkDecl.no_egress(),
        # 起草人是 clerk（clearance=public）：与 `scenario.write_artifact` 同口径。
        max_clearance=Clearance.PUBLIC,
        timeout_ms=5000,
        result_budget_chars=2000,
        protocol=Protocol_.BUILTIN,
        verify_spec={"mode": "readback", "fact": "business_state"},
        compensate="none",
    )


def build_specs() -> dict[str, ToolSpec]:
    """三个写工具的 ToolSpec（顺序同 `ALL_TOOLS`）。"""
    return {
        TOOL_DRAFT_WRITE: _spec(
            TOOL_DRAFT_WRITE,
            schema=_DRAFT_SCHEMA,
            idem="{task_id}:{args.revision}",
        ),
        TOOL_DRAFT_SUBMIT: _spec(
            TOOL_DRAFT_SUBMIT,
            schema=_SUBMIT_SCHEMA,
            idem="{task_id}:{args.revision}:submit",
        ),
        TOOL_REVISION_REVISE: _spec(
            TOOL_REVISION_REVISE,
            schema=_DRAFT_SCHEMA,
            idem="{task_id}:{args.revision}",
        ),
    }


# ---------------------------------------------------------------------------
# 适配器
# ---------------------------------------------------------------------------
class _ReviewBoundAdapter:
    """持有 review 服务 + 执行时主体；`rebind()` 支持同一 runtime 上重建服务。"""

    def __init__(self, review: Any, api_store: Any, root: Path) -> None:
        self._review = review
        self._api = api_store
        self.root = Path(root)
        self._subject: Subject | None = None

    def rebind(self, review: Any, api_store: Any, root: Path) -> None:
        if Path(root) != self.root:
            raise RuntimeError(
                f"artifacts root changed for a registered business tool: {self.root} -> {root}"
            )
        self._review = review
        self._api = api_store

    # -- 公共 --
    def tokens(self, result: Any) -> int:
        return 0

    def _task_view(self, task_id: str) -> dict[str, Any] | None:
        if self._subject is None:
            return None
        return self._review.get_task(task_id, self._subject, include_content=False)

    def _revision_view(self, task_id: str, revision: int) -> dict[str, Any] | None:
        if self._subject is None:
            return None
        return self._review.get_revision(task_id, int(revision), self._subject)


class DraftWriteAdapter(_ReviewBoundAdapter):
    """`biz.draft.write` / `biz.revision.revise`：写产物 + 记 revision。"""

    def __init__(self, tool: str, review: Any, api_store: Any, root: Path) -> None:
        if tool not in DRAFT_TOOLS:
            raise ValueError(f"not a draft tool: {tool!r}")
        super().__init__(review, api_store, root)
        self.tool = tool
        self._artifacts = FileArtifactAdapter(root)
        self._default_source = "revised" if tool == TOOL_REVISION_REVISE else "generated"

    # -- 读回（独立于 execute 的自报） --------------------------------
    def _observe(self, args: Mapping[str, Any]) -> dict[str, Any] | None:
        task_id = str(args.get("task_id") or "")
        if not task_id or "revision" not in args:
            return None
        revision = int(args["revision"])
        receipt = self._artifacts.readback(
            {"task_id": task_id, "revision": revision, "artifact": ARTIFACT_NAME}
        )
        if receipt is None:
            return None
        view = self._revision_view(task_id, revision)
        if view is None:
            return None
        task = self._task_view(task_id)
        if task is None:
            return None
        return {
            "task_id": task_id,
            "revision": revision,
            "state": task["state"],
            "artifact": receipt,
            "content_digest": view["content_digest"],
        }

    def readback(self, args: Mapping[str, Any]) -> Any:
        return self._observe(args)

    # -- 执行 ----------------------------------------------------------
    def _humanize(
        self, task_id: str, content: str, output: Any
    ) -> tuple[str, Any]:
        """S1/S3 的 `content` 归一成人类可读 markdown（结构化 JSON 留在 `output`）。

        DSH 真实会话里模型仍可能把场景 prompt 要求的整段 JSON 直接塞进
        `content`（2026-11-30 E193 前的实测形态：`draft.md` 首行是 `{"`）。
        这里做**确定性兜底**：识别出结构化 JSON 时，用
        `validators.business_markdown()` 渲染 `answer_md` / `minutes_md` 作为
        产物正文，并把这层 JSON 合进 `output`。模型按新 prompt 写 markdown 时
        本函数不改变任何东西。
        """
        task = self._task_view(task_id)
        if not task:
            return content, output
        key = str(task.get("scenario_key") or "").upper()
        if key not in _STRUCTURED_MARKERS:
            return content, output
        structured = _structured_json(content, key)
        if structured is None:
            return content, output
        merged: dict[str, Any] = dict(output) if isinstance(output, Mapping) else {}
        for name, value in structured.items():
            merged.setdefault(name, value)
        try:
            from scenarios import validators

            markdown = validators.business_markdown(
                key, task.get("input") or {}, structured
            )
        except Exception:  # noqa: BLE001 - 渲染失败不得吞掉已结构化的事实
            return content, merged
        return (markdown or content), merged

    def execute(self, args: Mapping[str, Any], ctx: Any) -> Any:
        self._subject = ctx.subject
        task_id = str(args.get("task_id") or ctx.task_id)
        if task_id != ctx.task_id:
            raise ValueError(
                f"args.task_id mismatch: {task_id!r} != ctx.task_id {ctx.task_id!r}"
            )
        revision = int(args["revision"])
        content, output = self._humanize(
            task_id, str(args["content"]), args.get("output")
        )
        source = str(args.get("source") or self._default_source)
        receipt = self._artifacts.execute(
            {
                "task_id": task_id,
                "revision": revision,
                "artifact": ARTIFACT_NAME,
                "content": content,
            },
            ctx,
        )
        self._review.add_revision(
            task_id,
            content=content,
            actor=ctx.subject,
            output=output,
            validation=args.get("validation"),
            artifact=receipt,
            source=source,
            request_id=args.get("request_id"),
            prompt_version=args.get("prompt_version"),
            prompt_fingerprint=args.get("prompt_fingerprint"),
        )
        return self._observe(args)


class DraftSubmitAdapter(_ReviewBoundAdapter):
    """`biz.draft.submit`：提交审批，读回 `pending_review`。"""

    def _observe(self, args: Mapping[str, Any]) -> dict[str, Any] | None:
        task_id = str(args.get("task_id") or "")
        if not task_id:
            return None
        task = self._task_view(task_id)
        if task is None:
            return None
        pending = task.get("pending_review") or {}
        if pending.get("id") is None or pending.get("revision") != args.get("revision"):
            return None
        return {
            "task_id": task_id,
            "state": task["state"],
            "review_id": pending["id"],
            "revision": int(pending.get("revision") or 0),
        }

    def readback(self, args: Mapping[str, Any]) -> Any:
        return self._observe(args)

    def execute(self, args: Mapping[str, Any], ctx: Any) -> Any:
        self._subject = ctx.subject
        task_id = str(args.get("task_id") or ctx.task_id)
        if task_id != ctx.task_id:
            raise ValueError(
                f"args.task_id mismatch: {task_id!r} != ctx.task_id {ctx.task_id!r}"
            )
        sla_hours = args.get("sla_hours")
        self._review.submit(task_id, ctx.subject, sla_hours=float(sla_hours) if sla_hours else None,
                            expected_revision=int(args["revision"]))
        return self._observe(args)


def _make_adapter(tool: str, review: Any, api_store: Any, root: Path) -> Any:
    if tool in DRAFT_TOOLS:
        return DraftWriteAdapter(tool, review, api_store, root)
    if tool == TOOL_DRAFT_SUBMIT:
        return DraftSubmitAdapter(review, api_store, root)
    raise KeyError(tool)


# ---------------------------------------------------------------------------
# 注册
# ---------------------------------------------------------------------------
def register(
    rt: Any,
    *,
    review: Any,
    api_store: Any = None,
    root: str | Path | None = None,
) -> dict[str, Any]:
    """幂等注册三个写工具；已注册且 spec 指纹一致则复用并重绑 review 服务。"""
    resolved_root = Path(root or rt.root)
    out: dict[str, Any] = {}
    for name, spec in build_specs().items():
        existing = rt.registry.get(name)
        if existing is not None:
            current_spec, adapter = existing
            if current_spec.fingerprint() != spec.fingerprint():
                raise RuntimeError(f"{name} already registered with a different spec")
            rebind = getattr(adapter, "rebind", None)
            if callable(rebind):
                rebind(review, api_store, resolved_root)
            out[name] = adapter
            continue
        adapter = _make_adapter(name, review, api_store, resolved_root)
        rt.registry.register(spec, adapter)
        out[name] = adapter
    return out


def require(rt: Any, tool: str) -> ToolSpec:
    item = rt.registry.get(tool)
    if item is None:
        raise BusinessWriteError(f"business tool not registered: {tool}")
    return item[0]


def idempotency_key(rt: Any, tool: str, args: Mapping[str, Any]) -> str:
    spec = require(rt, tool)
    template = spec.idempotency_key or ""
    return render_idempotency_key(
        template, task_id=str(args.get("task_id") or ""), step=int(args.get("revision") or 0), args=args
    )


def _reuse_call_id(rt: Any, tool: str, payload: Mapping[str, Any], task_id: str) -> str | None:
    """同参重试复用既有 `tool_calls` 行（E172"一调用一行"）。

    网关的 `call_id` 复用语义要求 (task, tool, args_digest) 三者一致，这里只挑
    **已提交**的行：未提交（failed/blocked）的行不复用，让重试如实记成新行。
    """
    digest = content_digest(dict(payload))
    for row in rt.store.list_tool_calls(task_id=task_id):
        if (
            row.get("tool") == tool
            and row.get("args_digest") == digest
            and row.get("status") == CallStatus.COMMITTED.value
        ):
            return str(row["id"])
    return None


def _replay_available(rt: Any, tool: str, payload: Mapping[str, Any], task_id: str) -> bool:
    """同参重放是否已在幂等表里提交过（网关会直接回放、不再执行）。

    状态机预检必须先让位给幂等回放：否则"重复提交/重复落同一版"会被状态机判 409，
    把 E172 的"一调用一行 + dedup_hit"语义破坏掉。
    """
    try:
        key = idempotency_key(rt, tool, payload)
    except Exception:  # noqa: BLE001 - 键不可渲染时交给后面的正常路径报错
        return False
    envelope = rt.store.get_envelope(key)
    if not isinstance(envelope, Mapping):
        return False
    return (
        str(envelope.get("status")) == "committed"
        and envelope.get("args_digest") == content_digest(dict(payload))
    )


def _invoke(
    rt: Any,
    tool: str,
    payload: Mapping[str, Any],
    ctx: InvokeContext,
) -> dict[str, Any]:
    require(rt, tool)
    call_id = _reuse_call_id(rt, tool, payload, ctx.task_id)
    result = rt.gateway.invoke(tool, dict(payload), ctx, call_id=call_id)
    if not result.ok:
        raise BusinessWriteError(
            f"{tool} failed: {result.reason or (result.error_kind.value if result.error_kind else 'unknown')}",
            result,
        )
    return {
        "tool": tool,
        "tool_call_id": result.tool_call_id,
        "dedup_hit": bool(result.dedup_hit),
        "idempotency_key": idempotency_key(rt, tool, payload),
        "receipt": result.digest,
        "output": dict(result.output or {}) if isinstance(result.output, Mapping) else result.output,
    }


def _context(
    *,
    task_id: str,
    revision: int,
    actor: Subject,
    session_id: str,
    trace_id: str,
    model: str,
    prompt_fingerprint: str,
) -> InvokeContext:
    return InvokeContext(
        task_id=task_id,
        step=int(revision),
        session_id=session_id or f"sess-{task_id}",
        subject=actor,
        # 与 `scenarios.artifacts.write_artifact` 同口径：人已在业务状态机里批准过
        # （draft → submit → review），这里不再产生第二张网关审批单。
        autonomy=Autonomy.AUTONOMOUS_WITH_AUDIT,
        model_id=model,
        prompt_fingerprint=prompt_fingerprint or "",
        trace_id=trace_id or f"tr-{task_id}",
        approver=None,
    )


def _assert_can_write(
    review: Any, task_id: str, actor: Subject, *, tool: str
) -> dict[str, Any]:
    """执行前预检：状态机不允许这个**写工具**就直接 409（不给网关的 BLOCKED 路径）。

    B2B 的判据是「工具 × 状态」而不是「有没有 revise 权限」：
    - `biz.draft.write`（新建初稿）只在 `draft`；
    - `biz.revision.revise`（改既有稿）只在 `draft` / `rejected`。
    这样"修订轮误用新建初稿"在服务端就被拦住（驳回→修订的证据链不再依赖 prompt）。
    """
    view = review.get_task(task_id, actor, include_content=False)
    if view.get("created_by") != actor.user_id:
        raise ReviewForbidden(
            f"only the creator can act on {task_id} (creator={view.get('created_by')})"
        )
    state = str(view.get("state") or "")
    allowed_states = REVISE_STATES if tool == TOOL_REVISION_REVISE else DRAFT_WRITE_STATES
    if state not in allowed_states:
        hint = _STATE_HINTS.get(state) or f"当前状态不可写（state={state or 'unknown'}）"
        raise StateConflict(f"{task_id} 当前状态 {state or 'unknown'} 不允许 {tool}：{hint}")
    if "revise" not in (view.get("allowed_actions") or []):
        # 兜底：状态过滤已覆盖，万一状态机新增状态仍按原口径报非法迁移。
        raise IllegalTransition(
            ReviewState(state),
            ReviewAction.REVISE,
            allowed_actions(ReviewState(state)),
        )
    return view


def _assert_can_submit(review: Any, task_id: str, actor: Subject) -> dict[str, Any]:
    """提交前置：有 revision、`validation.ok=true`；S1 还要引用核验通过（B2B）。

    只作用于**工具路径**（`biz.draft.submit` → 网关）。人工/旧 HTTP 提交
    （`POST /submit` 不带 `gateway`）仍是"把稿子交给人看"的动作，不在本函数范围内。
    """
    view = review.get_task(task_id, actor, include_content=False)
    if view.get("created_by") != actor.user_id:
        raise ReviewForbidden(
            f"only the creator can act on {task_id} (creator={view.get('created_by')})"
        )
    if "submit" not in (view.get("allowed_actions") or []):
        state = str(view.get("state") or "")
        hint = _STATE_HINTS.get(state) or f"当前状态不可提交（state={state or 'unknown'}）"
        raise StateConflict(f"{task_id} 当前状态 {state or 'unknown'} 不允许 biz_draft_submit：{hint}")
    head_rev = int(view.get("current_revision") or 0)
    if head_rev < 1:
        raise StateConflict(f"{task_id} 还没有 revision，不能提交（先落稿）")
    head = view.get("head") or {}
    validation = head.get("validation") if isinstance(head, Mapping) else None
    if not isinstance(validation, Mapping) or validation.get("ok") is not True:
        raise StateConflict(
            f"{task_id} r{head_rev} 还没有通过确定性校验（validation.ok != true）："
            "先按校验结果/驳回意见改稿；不要为过校验改事实或编造要素，也不要用新建初稿绕开"
        )
    if str(view.get("scenario_key") or "") == "S1":
        detail = review.get_revision(task_id, head_rev, actor)
        output = detail.get("output") if isinstance(detail, Mapping) else None
        check = (output or {}).get("citation_check") if isinstance(output, Mapping) else None
        if not isinstance(check, Mapping) or check.get("ok") is not True:
            raise StateConflict(
                f"{task_id} r{head_rev} 的 S1 引用核验未通过（citation_check.ok != true）："
                "逐字引用给定文档，或明确拒答（refused=true），然后再提交"
            )
    return view


# ---------------------------------------------------------------------------
# 业务 API（供 ScenarioService 调用）
# ---------------------------------------------------------------------------
def write_draft(
    rt: Any,
    *,
    review: Any,
    task_id: str,
    revision: int,
    request_id: str | None = None,
    content: str,
    actor: Subject,
    source: str = "generated",
    output: Any = None,
    validation: Any = None,
    assemble: bool = True,
    prompt_version: str | None = None,
    prompt_fingerprint: str | None = None,
    model: str = "dsh",
    session_id: str = "",
    trace_id: str = "",
) -> dict[str, Any]:
    """经网关写 `draft.md` 并记 revision；`source=revised` 走 `biz.revision.revise`。"""
    if source not in REVISION_SOURCES:
        raise ValueError(f"unknown revision source: {source!r}")
    tool = TOOL_REVISION_REVISE if source == "revised" else TOOL_DRAFT_WRITE
    payload: dict[str, Any] = {
        "task_id": task_id,
        "revision": int(revision),
        "content": content,
        "source": source,
        "assemble": bool(assemble),
        "model": model or "dsh",
        "prompt_version": str(prompt_version or ""),
        "prompt_fingerprint": str(prompt_fingerprint or ""),
    }
    if request_id:
        payload["request_id"] = request_id
    if isinstance(output, Mapping):
        payload["output"] = dict(output)
    if isinstance(validation, Mapping):
        payload["validation"] = dict(validation)
    if not _replay_available(rt, tool, payload, task_id):
        view = _assert_can_write(review, task_id, actor, tool=tool)
        # WP13-B1：目标 revision 已被占用（同号不同内容的重试）是**状态冲突**，
        # 必须在网关执行前显式 409。否则 IntegrityError 会被网关归为"不可重试执行失败"
        # （reason=execution_failed），API 层只能给 500 —— 验收文档 §2 第 3 条登记的缺陷。
        head = int(view.get("current_revision") or 0)
        if int(revision) <= head:
            raise StateConflict(
                f"revision {int(revision)} already exists for {task_id} (head={head}); "
                "re-read the latest revision and retry"
            )
    ctx = _context(
        task_id=task_id,
        revision=int(revision),
        actor=actor,
        session_id=session_id,
        trace_id=trace_id,
        model=model,
        prompt_fingerprint=str(prompt_fingerprint or ""),
    )
    invoked = _invoke(rt, tool, payload, ctx)
    observed = invoked["output"] if isinstance(invoked["output"], Mapping) else {}
    return {
        "task_id": task_id,
        "revision": int(observed.get("revision") or revision),
        "state": observed.get("state"),
        "source": source,
        "artifact": observed.get("artifact"),
        "content_digest": observed.get("content_digest"),
        "content": content,
        "validation": validation,
        "assemble": bool(assemble),
        **{k: invoked[k] for k in ("tool", "tool_call_id", "dedup_hit", "idempotency_key", "receipt")},
    }


def submit_draft(
    rt: Any,
    *,
    review: Any,
    task_id: str,
    revision: int,
    actor: Subject,
    sla_hours: float | None = None,
    session_id: str = "",
    trace_id: str = "",
) -> dict[str, Any]:
    """经网关提交审批（幂等键 `{task}:{rev}:submit`），读回 `pending_review`。"""
    payload: dict[str, Any] = {"task_id": task_id, "revision": int(revision)}
    if sla_hours is not None:
        payload["sla_hours"] = float(sla_hours)
    if not _replay_available(rt, TOOL_DRAFT_SUBMIT, payload, task_id):
        _assert_can_submit(review, task_id, actor)
    ctx = _context(
        task_id=task_id,
        revision=int(revision),
        actor=actor,
        session_id=session_id,
        trace_id=trace_id,
        model="dsh",
        prompt_fingerprint="",
    )
    invoked = _invoke(rt, TOOL_DRAFT_SUBMIT, payload, ctx)
    observed = invoked["output"] if isinstance(invoked["output"], Mapping) else {}
    return {
        "task_id": task_id,
        "state": observed.get("state"),
        "review_id": observed.get("review_id"),
        "revision": int(observed.get("revision") or revision),
        **{k: invoked[k] for k in ("tool", "tool_call_id", "dedup_hit", "idempotency_key", "receipt")},
    }


__all__ = [
    "ALL_TOOLS",
    "ARTIFACT_NAME",
    "BusinessWriteError",
    "DRAFT_TOOLS",
    "DraftSubmitAdapter",
    "DraftWriteAdapter",
    "REVISION_SOURCES",
    "TOOL_DRAFT_SUBMIT",
    "TOOL_DRAFT_WRITE",
    "TOOL_REVISION_REVISE",
    "build_specs",
    "idempotency_key",
    "register",
    "require",
    "submit_draft",
    "write_draft",
]
