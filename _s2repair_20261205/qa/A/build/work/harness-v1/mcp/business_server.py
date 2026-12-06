"""MCP stdio server：业务工具面（D2）。

职责边界
--------
本服务器**不持有任何业务状态**：它把每个工具调用翻译成对既有 HTTP API 的调用
（`BIZ_API_BASE`，默认无端口——**必须显式配置，缺即启动失败**）。真正的写发生在
API 进程内，由 `ScenarioService` 交给网关（validate→decide→claim→execute→verify→
commit + journal begin/commit），因此两条哈希链（gov 审计链 / 人审审计链）都只有
一个写入者，不会被跨进程抢写打断。

六个工具
--------
======================  ====  ========================================================
工具                     读写  后端动作
======================  ====  ========================================================
`biz.read_context`      只读  `GET /v1/scenarios/tasks/{id}`；无 id 时读模板/样例/状态机
`biz.draft_write`       写    `POST /tasks/open`（无 task_id 时）→ `POST /tasks/{id}/drafts`
`biz.draft_validate`    只读  确定性校验（`scenarios.validators`），不产生任何写
`biz.draft_submit`      写    `POST /tasks/{id}/submit`（body `{"gateway": true}`）
`biz.revision_revise`   写    `POST /tasks/{id}/drafts`（`source="revised"`）
`biz.task_status`       只读  `GET /v1/scenarios/tasks/{id}`
======================  ====  ========================================================

链接记录（`BIZ_LINKS_PATH`，默认 `<BIZ_RUN_DIR>/mcp-links.ndjson`）
-----------------------------------------------------------------
只有**写**工具追加一行（每次写工具调用一行，含失败调用）：

    {"ts": "...", "tool": "biz.draft.write", "idempotency_key": "task-0001:1",
     "args_digest": "sha256:...", "http_request_id": "req-...", "http_status": 200,
     "dsh_session_id": "...", "dsh_call_id": "...", "join_kind": "exact"}

`args_digest = sha256(canonical_json(去掉 `_` 前缀键的参数))`；只读工具**不写 links、
不产 journal**（E172 口径：一调用一行只针对写调用）。

`_dsh` 与 `join_kind`
---------------------
每个工具都允许可选 `_dsh: {session_id, call_id}`。两者都非空才记 `exact`；
缺省/只有一半记 `heuristic`（**禁止把缺省静默当 exact**）。

为什么用低层 `mcp.server.Server` 而不是 `FastMCP`
--------------------------------------------------
FastMCP 从 Python 签名生成 schema，但**拒绝 `_` 开头的参数名**
（`InvalidSignature: Parameter _dsh ... cannot start with '_'`，实测 mcp 1.27.0）。
工具契约要求 `_dsh`，所以这里改用 SDK 的低层 Server：`list_tools` 返回显式
inputSchema，`call_tool` 调用同名 Python 处理器。stdio 传输、env 读路径、结构化
dict 返回、只读/写入分离都与 `controlplane/lab_gateway_server.py` 同口径。

启动：
    python mcp/business_server.py          # 需要 BIZ_API_BASE
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import quote

HARNESS = Path(__file__).resolve().parents[1]
for _p in (HARNESS, HARNESS / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import anyio  # noqa: E402 - mcp 的依赖，用于把阻塞调用挪到工作线程
import httpx  # noqa: E402
from mcp import types  # noqa: E402
from mcp.server import Server  # noqa: E402
from mcp.server.stdio import stdio_server  # noqa: E402

SERVER_NAME = "gov-business"
SERVER_VERSION = "0.1.0"
DEFAULT_API_KEY = "clerk-key"
DEFAULT_TASK_TIMEOUT_MS = 30000
HTTP_TIMEOUT_S = 120.0

SCENARIO_KEYS: tuple[str, ...] = ("S1", "S2", "S3")
REVISION_SOURCES: tuple[str, ...] = ("generated", "revised", "manual")

SCENARIO_DIR = HARNESS / "scenarios"
TEMPLATES_DIR = SCENARIO_DIR / "templates"
FIXTURES_DIR = SCENARIO_DIR / "e2e" / "fixtures"
PROMPTS_DIR = SCENARIO_DIR / "prompts"
#: 岗位技能目录（与 DSH profile 的 `skill-filesystem` 白名单根同源；只作只读索引返回）
SKILLS_DIR = HARNESS / "dsh" / "skills"

#: MCP 工具名（下划线）→ 链接/文档里的点号协议名
PROTOCOL_TOOL_NAMES: dict[str, str] = {
    "biz_read_context": "biz.read.context",
    "biz_draft_write": "biz.draft.write",
    "biz_draft_validate": "biz.draft.validate",
    "biz_draft_submit": "biz.draft.submit",
    "biz_revision_revise": "biz.revision.revise",
    "biz_task_status": "biz.task.status",
}
TOOL_NAMES: tuple[str, ...] = tuple(PROTOCOL_TOOL_NAMES)

#: 写工具（只有它们写 links）
WRITE_TOOL_NAMES: tuple[str, ...] = (
    "biz_draft_write",
    "biz_draft_submit",
    "biz_revision_revise",
)


class ConfigError(RuntimeError):
    """启动期配置缺失/非法（fail-fast，不静默默认到生产端口）。"""


# ---------------------------------------------------------------------------
# 配置（全部来自 env；不写死端口）
# ---------------------------------------------------------------------------
def api_base() -> str:
    raw = str(os.environ.get("BIZ_API_BASE") or "").strip()
    if not raw:
        raise ConfigError(
            "BIZ_API_BASE is required (e.g. http://127.0.0.1:8000); "
            "refusing to guess a business API endpoint"
        )
    return raw.rstrip("/")


def api_key() -> str:
    return str(os.environ.get("BIZ_API_KEY") or DEFAULT_API_KEY)


def run_dir() -> Path:
    raw = str(os.environ.get("BIZ_RUN_DIR") or "").strip()
    path = Path(raw) if raw else HARNESS / "runs" / "business-mcp"
    return path.expanduser().resolve()


def links_path() -> Path:
    raw = str(os.environ.get("BIZ_LINKS_PATH") or "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return run_dir() / "mcp-links.ndjson"


def task_timeout_ms() -> int:
    raw = str(os.environ.get("BIZ_TASK_TIMEOUT_MS") or "").strip()
    if not raw:
        return DEFAULT_TASK_TIMEOUT_MS
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"BIZ_TASK_TIMEOUT_MS must be an integer, got {raw!r}") from exc
    if value <= 0:
        raise ConfigError(f"BIZ_TASK_TIMEOUT_MS must be > 0, got {value}")
    return value


# ---------------------------------------------------------------------------
# 小工具：结构化返回 / 参数清洗 / digest
# ---------------------------------------------------------------------------
def _error(code: str, message: str, status: int = 0, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "code": str(code),
        "message": str(message)[:600],
        "status": int(status),
    }
    body.update(extra)
    return {"ok": False, "error": body}


def _clean(args: Mapping[str, Any] | None) -> dict[str, Any]:
    """去掉所有 `_` 前缀键（与 `controlplane/lab_gateway._clean` 同义）。"""
    return {k: v for k, v in dict(args or {}).items() if not str(k).startswith("_")}


def args_digest(args: Mapping[str, Any] | None) -> str:
    payload = json.dumps(
        _clean(args), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _dsh_fields(dsh: Any) -> tuple[str | None, str | None, str]:
    """返回 `(session_id, call_id, join_kind)`；缺一半也记 heuristic。"""
    if isinstance(dsh, Mapping):
        session_id = str(dsh.get("session_id") or "").strip() or None
        call_id = str(dsh.get("call_id") or "").strip() or None
        if session_id and call_id:
            return session_id, call_id, "exact"
        return session_id, call_id, "heuristic"
    return None, None, "heuristic"


_LINKS_LOCK = threading.Lock()


def append_link(
    *,
    tool: str,
    idempotency_key: str,
    digest: str,
    http_request_id: str,
    http_status: int,
    dsh: Any,
) -> dict[str, Any]:
    """写一行 links（每次写工具调用恰好一行；失败调用同样留痕）。"""
    session_id, call_id, join_kind = _dsh_fields(dsh)
    record = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "tool": PROTOCOL_TOOL_NAMES.get(tool, tool),
        "idempotency_key": str(idempotency_key),
        "args_digest": digest,
        "http_request_id": str(http_request_id),
        "http_status": int(http_status),
        "dsh_session_id": session_id,
        "dsh_call_id": call_id,
        "join_kind": join_kind,
    }
    path = links_path()
    with _LINKS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            fh.flush()
    return record


def read_links() -> list[dict[str, Any]]:
    """读回 links（测试与排障用；只读）。"""
    path = links_path()
    if not path.is_file():
        return []
    out: list[dict[str, Any]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        if raw.strip():
            out.append(json.loads(raw))
    return out


# ---------------------------------------------------------------------------
# HTTP（可注入 client，测试用 TestClient 走 ASGI 内，不启端口）
# ---------------------------------------------------------------------------
_HTTP: httpx.Client | None = None


def set_http_client(client: httpx.Client | None) -> None:
    """注入 HTTP client（测试）；传 None 恢复"按 env 新建"。"""
    global _HTTP
    _HTTP = client


def http_client() -> httpx.Client:
    if _HTTP is not None:
        return _HTTP
    return httpx.Client(base_url=api_base(), timeout=HTTP_TIMEOUT_S)


def _new_request_id() -> str:
    return f"req-{os.urandom(6).hex()}"


def request(
    method: str,
    path: str,
    *,
    json_body: Mapping[str, Any] | None = None,
    params: Mapping[str, Any] | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """发一次 HTTP 请求，返回 {status, payload, request_id, replay}。"""
    request_id = _new_request_id()
    headers = {
        "Authorization": f"Bearer {api_key()}",
        "X-Request-Id": request_id,
        "Accept": "application/json",
        # 每次请求都带幂等键（写调用用稳定键，读调用用一次性键）
        "Idempotency-Key": idempotency_key or f"mcp-{request_id}",
    }
    try:
        client = http_client()
        response = client.request(
            method,
            path,
            json=dict(json_body) if json_body is not None else None,
            params=dict(params) if params else None,
            headers=headers,
            timeout=HTTP_TIMEOUT_S,
        )
    except Exception as exc:  # noqa: BLE001 - 连接失败也要结构化返回
        return {
            "status": 0,
            "payload": _error("transport_error", f"{type(exc).__name__}: {exc}"),
            "request_id": request_id,
            "replay": False,
        }
    try:
        payload: Any = response.json()
    except ValueError:
        payload = {"raw": response.text[:2000]}
    return {
        "status": int(response.status_code),
        "payload": payload,
        "request_id": request_id,
        "replay": str(response.headers.get("Idempotent-Replay", "")).lower() == "true",
    }


def _passthrough(resp: Mapping[str, Any], *, tool: str) -> dict[str, Any]:
    """把 HTTP 错误原样透传成 `ok:false`（绝不把 4xx 包装成成功）。"""
    payload = resp.get("payload")
    code = "http_error"
    message = f"HTTP {resp['status']} from business API"
    details: dict[str, Any] = {}
    if isinstance(payload, Mapping):
        err = payload.get("error")
        if isinstance(err, Mapping):
            code = str(err.get("code") or code)
            message = str(err.get("message") or message)
            raw_details = err.get("details")
            if isinstance(raw_details, Mapping):
                details = dict(raw_details)
        elif payload.get("ok") is False and isinstance(payload.get("error"), Mapping):
            code = str(payload["error"].get("code") or code)
            message = str(payload["error"].get("message") or message)
    out = _error(code, message, int(resp["status"]), http_request_id=resp["request_id"])
    if details:
        out["error"]["details"] = details
    out["tool"] = PROTOCOL_TOOL_NAMES.get(tool, tool)
    return out


def _ok(tool: str, **fields: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"ok": True, "tool": PROTOCOL_TOOL_NAMES.get(tool, tool)}
    body.update(fields)
    return body


# ---------------------------------------------------------------------------
# 只读素材（biz_read_context 无 task_id 时用）
# ---------------------------------------------------------------------------
def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(HARNESS).as_posix()
    except ValueError:  # pragma: no cover - 目录都在仓库内
        return str(path)


def _markdown_index(directory: Path, prefix: str | None) -> list[dict[str, Any]]:
    if not directory.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.md")):
        if prefix and not path.name.startswith(prefix):
            continue
        text = path.read_text(encoding="utf-8")
        out.append(
            {
                "name": path.stem,
                "path": _rel(path),
                "chars": len(text),
                "head": text[:240],
            }
        )
    return out


def _samples(scenario_key: str | None) -> list[dict[str, Any]]:
    if not FIXTURES_DIR.is_dir():
        return []
    out: list[dict[str, Any]] = []
    for path in sorted(FIXTURES_DIR.glob("*_demo.json")):
        key = path.stem.split("_", 1)[0].upper()
        if scenario_key and key != scenario_key:
            continue
        data = json.loads(path.read_text(encoding="utf-8"))
        out.append(
            {
                "scenario": key,
                "file": _rel(path),
                "name": data.get("name", key),
                "note": data.get("note", ""),
                "input": data.get("input"),
                "has_sample_output": "sample_output" in data,
            }
        )
    return out


def _review_state_machine() -> dict[str, Any]:
    """人审状态机说明（只读 import；不建库、不写任何状态）。"""
    try:
        from review.state import (
            REASON_CODES,
            ReviewState,
            allowed_actions,
        )

        return {
            "states": [state.value for state in ReviewState],
            "transitions": [
                {
                    "state": state.value,
                    "actions": [action.value for action in allowed_actions(state)],
                }
                for state in ReviewState
            ],
            "reason_codes": list(REASON_CODES),
            "approval_note": (
                "起草人（clerk）提交后由 reviewer/admin 审批；提交人不能自审；"
                "未批准的 finalize 会落 review 审计 finalize.denied 并返回 409。"
            ),
        }
    except Exception as exc:  # noqa: BLE001 - 状态机说明缺失不应让只读调用失败
        return {"error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# B2A：业务契约块 + 当前状态可用工具（模型上下文里的「能做什么 / 不能做什么」）
# ---------------------------------------------------------------------------
# 契约同源四处（ADR 0001 §Decision 4）：AGENTS.md（根）、office preset persona、
# 本模块的 `contract` 块、docs/office-business-contract.md。措辞可以不同，结论必须一致。
# 只读工具返回它，是为了让模型**每次读上下文都被同一份铁律覆盖**，而不是靠 prompt 记性。
CONTRACT: dict[str, Any] = {
    "runtime": "DSH 是唯一 Agent 运行时；本会话的每一版产物都经六步网关落库并留审计链。",
    "division": (
        "AI 只起草：审核、批准、定稿、对外答复都由人做；提交人不能自审，"
        "模型不得自批自签，也不得声称已定稿/已发送。"
    ),
    "gateway": (
        "六步网关 validate→decide→claim→execute→verify→commit：读上下文 → 写稿 → "
        "确定性校验 → 提交审批；每一步都要真实调用工具，不要在回复里描述。"
    ),
    "write_preconditions": (
        "写工具有服务端状态前置（违反一律 409，不靠提示词）：新建初稿(biz_draft_write)只在 "
        "draft；修订(biz_revision_revise)只在 draft/rejected；提交(biz_draft_submit)要求最近"
        "一版 validation.ok=true，S1 还要求引用核验 citation_check.ok=true。"
    ),
    "no_fabrication": (
        "不得编造文号、条款、数字、金额、电话、时限、人名；依据只能来自给定材料/要素表，"
        "没有依据就写“依据有关规定”或拒答，不要补一个看起来像的。"
    ),
    "s1": (
        "S1：quote 必须是文档中逐字连续的片段、article 写真实条号、doc_id 只能取输入文档；"
        "不可答就拒答（refused=true 并说明缺什么）；不写文档外知识。"
    ),
    "s2": (
        "S2：只写正文；标题、主送、落款、成文日期、联系方式块由装配器生成，"
        "正文里不得出现联系人/联系电话。通知的依据逐项核对参考材料。材料缺项留待人工；工作日期、报送和考核只写本任务明示的要求。"
    ),
    "s3": (
        "S3：决议逐条人工确认；责任人必须逐字来自参会名单；期限必须可解析成日期，"
        "不能解析就写“待定”交人工，不要猜。"
    ),
    "no_finalize": "本工具面没有 approve / finalize：定稿只能由人工批准后经业务 API 完成。",
    "sources": ["AGENTS.md", "docs/office-business-contract.md", "dsh/skills/*/SKILL.md"],
}

#: 只读工具：任何状态都可用（不产 links、不产 journal）
READ_TOOL_NAMES: tuple[str, ...] = ("biz_read_context", "biz_draft_validate", "biz_task_status")
#: 初稿/修订两种写工具 + 提交
NEW_DRAFT_TOOLS: tuple[str, ...] = ("biz_draft_write", "biz_revision_revise", "biz_draft_submit")


def allowed_tools(
    state: str = "",
    *,
    has_task: bool = False,
) -> dict[str, Any]:
    """当前任务状态下**可用的写工具**（按人审状态机派生，不猜）。

    关键约束（B2B 之后任务书不再给逐步脚本，靠这里表达）：
    **修订轮不要用 `biz_draft_write`**——它是"新建初稿"，会把本轮写成 `generated`，
    驳回→修订的证据链就断了；修订只能走 `biz_revision_revise`。
    """
    key = str(state or "").strip().lower()
    if not has_task or not key:
        return {
            "state": key or "unknown",
            "write": list(NEW_DRAFT_TOOLS),
            "read_only": list(READ_TOOL_NAMES),
            "note": (
                "还没有 task_id：先读上下文/模板，或按任务开任务；"
                "落初稿用 biz_draft_write（新建），改既有稿用 biz_revision_revise。"
            ),
        }
    if key == "draft":
        return {
            "state": key,
            "write": list(NEW_DRAFT_TOOLS),
            "read_only": list(READ_TOOL_NAMES),
            "note": (
                "编辑中：初稿新建用 biz_draft_write；改既有 revision 用 biz_revision_revise"
                "（不要重复新建初稿），改完再校验、再提交。"
            ),
        }
    if key == "rejected":
        return {
            "state": key,
            "write": ["biz_revision_revise", "biz_draft_submit"],
            "read_only": list(READ_TOOL_NAMES),
            "note": (
                "已驳回：只能 biz_revision_revise 起新 revision（**不要用 biz_draft_write**，"
                "它会把这一轮写成新建初稿），改完再 biz_draft_submit。"
            ),
        }
    if key == "expired":
        return {
            "state": key,
            "write": ["biz_draft_submit"],
            "read_only": list(READ_TOOL_NAMES),
            "note": "审批超时：内容不变，重新提交（biz_draft_submit）即可；不要新建初稿。",
        }
    if key == "pending_review":
        return {
            "state": key,
            "write": [],
            "read_only": list(READ_TOOL_NAMES),
            "note": "待人工审批：本轮没有可用写工具；等批准或驳回（驳回后走修订）。",
        }
    if key == "approved":
        return {
            "state": key,
            "write": [],
            "read_only": list(READ_TOOL_NAMES),
            "note": "已批准：定稿只能由人工 finalize，模型没有写工具、也不要尝试。",
        }
    if key == "final":
        return {
            "state": key,
            "write": [],
            "read_only": list(READ_TOOL_NAMES),
            "note": "已定稿：final 只读；要改只能由人起新 revision（新周期），旧快照保留。",
        }
    return {
        "state": key,
        "write": [],
        "read_only": list(READ_TOOL_NAMES),
        "note": f"未知状态 {key!r}：不猜，按只读处理；先用 biz_task_status 确认状态。",
    }


def _task_for_model(payload: Mapping[str, Any]) -> dict[str, Any]:
    """模型侧任务视图（B2B）：去掉重复的大段输入/正文，其余字段一个不动。

    现场证据（`runs/e2e/b2b-20261201/b2b-e2e-01|02`）：模型把本函数返回的整份 `input`
    再抄进 `biz_draft_validate` / `biz_draft_write` 的参数，长 JSON 生成出错 →
    DSH 判 `MALFORMED_RESPONSE` 直接终止会话（不是业务 409）。
    任务输入与上一版正文**已经写在 DSH 任务书里**（`render_prompt` + `previous`），
    这里不再重复返回：`input`、`head.content`、`head.output` 三个重复项被去掉。
    """
    view = dict(payload)
    data = view.pop("input", None) or {}
    if view.get("scenario_key") == "S2" and data.get("doc_type") == "通知":
        # Return only literal citations from this task, alongside the ordinary read receipt.
        url = re.compile(r"""https?://[^\s<>"'《》【】（）()，。；、！？]+""")
        links = [match[0] for ref in data.get("references") or []
                 for match in url.finditer(ref.get("text") or "")]
        view["notice_reference_urls"] = list(dict.fromkeys(links))
    head = view.get("head")
    if isinstance(head, Mapping):
        head = dict(head)
        head.pop("content", None)
        head.pop("output", None)
        view["head"] = head
    return view


# ---------------------------------------------------------------------------
# 工具 1：biz_read_context（只读）
# ---------------------------------------------------------------------------
def biz_read_context(
    task_id: str = "",
    scenario: str = "",
    include_samples: bool = True,
    _dsh: Any = None,
) -> dict[str, Any]:
    """读上下文：有 task_id 读任务详情；没有则读模板/样例/prompt/状态机（全只读）。

    B2A 起，两种成功返回都带 `contract`（业务铁律块）与 `allowed_tools`
    （当前状态下可用的**写**工具）；既有字段一个不动（只增不改）。
    B2B 起，任务视图去掉 `input` / `head.content` / `head.output` 三个重复项
    （任务书已经给了；见 `_task_for_model` 的现场证据）。
    """
    del _dsh  # 只读工具不写 links，`_dsh` 仅用于签名一致性
    if task_id:
        resp = request("GET", f"/v1/scenarios/tasks/{quote(str(task_id), safe='')}")
        if resp["status"] != 200:
            return _passthrough(resp, tool="biz_read_context")
        task = resp["payload"] if isinstance(resp.get("payload"), Mapping) else {}
        return _ok(
            "biz_read_context",
            read_only=True,
            http_status=resp["status"],
            http_request_id=resp["request_id"],
            task=_task_for_model(task),
            contract=CONTRACT,
            allowed_tools=allowed_tools(
                str(task.get("state") or ""), has_task=bool(task)
            ),
        )
    key: str | None = None
    if scenario:
        key = str(scenario).strip().upper()
        if key not in SCENARIO_KEYS:
            return _error(
                "invalid_request",
                f"unknown scenario: {scenario!r}; allowed={list(SCENARIO_KEYS)}",
            )
    prefix = f"{key}-" if key else None
    return _ok(
        "biz_read_context",
        read_only=True,
        http_status=0,
        scenario=key,
        templates=_markdown_index(TEMPLATES_DIR, prefix),
        prompts=_markdown_index(PROMPTS_DIR, prefix),
        samples=_samples(key) if include_samples else [],
        review_state_machine=_review_state_machine(),
        sources={
            "templates": _rel(TEMPLATES_DIR),
            "prompts": _rel(PROMPTS_DIR),
            "fixtures": _rel(FIXTURES_DIR),
            "skills": _rel(SKILLS_DIR),
        },
        contract=CONTRACT,
        allowed_tools=allowed_tools("", has_task=False),
    )


# ---------------------------------------------------------------------------
# 工具 2：biz_draft_write（写）
# ---------------------------------------------------------------------------
def _open_body(
    scenario: str,
    input_data: Any,
    title: str,
    sla_hours: float | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {"scenario": scenario, "input": input_data}
    if title:
        body["title"] = title
    if sla_hours is not None:
        body["sla_hours"] = sla_hours
    return body


def _warn(message: str) -> None:
    print(f"[gov-business] WARN {message}", file=sys.stderr, flush=True)


def _task_view(task_id: str) -> dict[str, Any]:
    if not task_id:
        return {}
    resp = request("GET", f"/v1/scenarios/tasks/{quote(str(task_id), safe='')}")
    payload = resp.get("payload") if isinstance(resp.get("payload"), Mapping) else {}
    return dict(payload) if isinstance(payload, Mapping) else {}


def _s2_assembled(
    content: str,
    *,
    task_id: str,
    scenario_key: str,
    input_data: Any,
    tool: str,
) -> tuple[str, bool]:
    """S2 工具层装配：与 mock/C5 **共用** `validators.validate_s2`（不复制规则）。

    返回 `(content, assemble_flag)`：
      - 装配成功 → `(装配稿, False)`（下游知道已装配，不再二次装配）；
      - 非 S2 / 已是装配稿 / 拿不到要素表 / 装配异常 → `(原 content, True)`，
        异常时打 warning，绝不静默篡改或伪造落款。
    """
    try:
        from datetime import date

        from scenarios import validators
        from scenarios.real_generator import to_chinese_date

        if not isinstance(content, str):
            return content, True
        key = str(scenario_key or "").strip().upper()
        view: dict[str, Any] = {}
        if task_id:
            view = _task_view(task_id)
            key = str(view.get("scenario_key") or "").strip().upper()
        if key != "S2":
            return content, True
        data = view.get("input") if task_id else input_data
        if isinstance(data, Mapping) and data.get("doc_type") != "通知":
            if content.lstrip().startswith("#") or validators.format_structure(content)["ok"]:
                return content, True
        if not isinstance(data, Mapping):
            _warn(f"{tool}: S2 装配跳过（拿不到任务 input），保持原 content")
            return content, True
        result = validators.validate_s2(
            dict(data),
            content,
            assemble=True,
            date_cn=to_chinese_date(date.today()),
            model_raw=content,
            request_id=f"assemble-{task_id or 'open'}",
        )
        draft = str(result.get("draft_md") or "")
        if not draft.strip():
            return content, True
        _warn(f"{tool}: S2 装配生效（标题/主送/落款/成文日期按要素表装配）")
        return draft, False
    except Exception as exc:  # noqa: BLE001 - 装配失败不得让业务写失败
        _warn(f"{tool}: S2 装配失败，保持原 content: {type(exc).__name__}: {exc}")
        return content, True


def _s1_titled(
    content: str,
    *,
    task_id: str,
    scenario_key: str,
    input_data: Any,
    output: Any,
    tool: str,
) -> str:
    """S1 工具层**标题归一**：与 mock/C5 共用 `validators.validate_s1().answer_md`。

    DSH 契约里 S1 的正文是模型手写 markdown（没有强制标题），E199 就出现过
    `final/S1-*.md` 首行是纯正文、没有 `#` 的政策问答。这里**不新增规则**：
    正文不以 `#` 开头时，直接用 `validate_s1` 的 `answer_md`（`# 政策法规问答`
    + 正文 + 引用清单）替换；已带标题 → 原样返回（不重复加标题），避免二次标题。

    失败模式一律"保持原 content + warning"：拿不到 S1 的 `output`（refused/answer/
    citations）、拿不到任务 input、结构不合法 → 原样落库，绝不伪造引用或标题。
    """
    try:
        from scenarios import validators

        key = str(scenario_key or "").strip().upper()
        view: dict[str, Any] = {}
        if key != "S1":
            if not task_id:
                return content
            view = _task_view(task_id)
            key = str(view.get("scenario_key") or "").strip().upper()
        if key != "S1":
            return content
        # 已带标题（模型自己写了 `# …`）→ 不再归一，避免重复标题。
        if content.lstrip().startswith("#"):
            return content
        parsed: Any = output if isinstance(output, Mapping) else None
        if parsed is None:
            # 兼容旧契约：S1 的 `content` 可能是严格 JSON（`{refused,answer,citations}`）
            stripped = content.strip()
            if stripped.startswith("{") and stripped.endswith("}"):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    parsed = None
        if not isinstance(parsed, Mapping):
            _warn(f"{tool}: S1 标题归一跳过（拿不到结构化 output），保持原 content")
            return content
        data = input_data if isinstance(input_data, Mapping) else None
        if data is None:
            if not view:
                view = _task_view(task_id)
            data = view.get("input")
        if not isinstance(data, Mapping):
            _warn(f"{tool}: S1 标题归一跳过（拿不到任务 input），保持原 content")
            return content
        result = validators.validate_s1(
            dict(data),
            dict(parsed),
            model_raw=content,
            request_id=f"assemble-{task_id or 'open'}",
        )
        answer_md = str(result.get("answer_md") or "")
        if not answer_md.strip() or answer_md.strip() == content.strip():
            return content
        _warn(f"{tool}: S1 标题归一生效（按 validate_s1().answer_md 补 `# 政策法规问答`）")
        return answer_md
    except Exception as exc:  # noqa: BLE001 - 归一失败不得让业务写失败
        _warn(f"{tool}: S1 标题归一失败，保持原 content: {type(exc).__name__}: {exc}")
        return content


def biz_draft_write(
    content: str = "",
    task_id: str = "",
    scenario: str = "",
    input: Any = None,
    title: str = "",
    sla_hours: float | None = None,
    revision: int | str | None = None,
    source: str = "generated",
    assemble: bool = True,
    output: Any = None,
    _dsh: Any = None,
) -> dict[str, Any]:
    """写一版 draft.md：无 task_id 时先 `POST /tasks/open`，再 `POST /tasks/{id}/drafts`。

    `output`（WP8/e199）：结构化模型输出（S1 的 citations / S3 的 decisions），与
    `content`（markdown 正文）分开传递；缺省 None 时行为与旧版完全一致。
    """
    raw_args = {
        "content": content,
        "task_id": task_id,
        "scenario": scenario,
        "input": input,
        "title": title,
        "sla_hours": sla_hours,
        "revision": revision,
        "source": source,
        "assemble": assemble,
        "output": output,
        "_dsh": _dsh,
    }
    digest = args_digest(raw_args)
    deadline = time.monotonic() + task_timeout_ms() / 1000.0
    link_key = ""
    http_status = 0
    request_id = ""

    def _finish_failure(result: dict[str, Any], key: str) -> dict[str, Any]:
        append_link(
            tool="biz_draft_write",
            idempotency_key=key,
            digest=digest,
            http_request_id=request_id,
            http_status=http_status,
            dsh=_dsh,
        )
        result["args_digest"] = digest
        return result

    if not str(content or "").strip():
        return _error("invalid_request", "content must be a non-empty string")
    if source not in REVISION_SOURCES:
        return _error(
            "invalid_request",
            f"unknown source: {source!r}; allowed={list(REVISION_SOURCES)}",
        )
    if not task_id and not (scenario and input is not None):
        return _error(
            "invalid_request",
            "either task_id, or both scenario and input, are required",
        )

    # WP8（e199）：S2 工具层装配 —— 模型只写正文，标题/主送/落款/成文日期由
    # `validators.validate_s2(assemble=True)`（与 mock/C5 同一函数）装配后落盘。
    # WP9（a2）：S1 工具层标题归一（同一模式，复用 `validate_s1().answer_md`）。
    assemble_flag = bool(assemble)
    if assemble_flag:
        content, assemble_flag = _s2_assembled(
            content,
            task_id=task_id,
            scenario_key=scenario,
            input_data=input,
            tool="biz_draft_write",
        )
        content = _s1_titled(
            content,
            task_id=task_id,
            scenario_key=scenario,
            input_data=input,
            output=output,
            tool="biz_draft_write",
        )
        raw_args["content"] = content
        raw_args["assemble"] = assemble_flag
        digest = args_digest(raw_args)

    opened = False
    if not task_id:
        link_key = f"open:{digest[:24]}"
        if time.monotonic() > deadline:
            return _finish_failure(_error("timeout", "task timeout exceeded before open"), link_key)
        resp = request(
            "POST",
            "/v1/scenarios/tasks/open",
            json_body=_open_body(
                str(scenario).strip().upper(), input, title, sla_hours
            ),
            idempotency_key=link_key,
        )
        http_status, request_id = resp["status"], resp["request_id"]
        if resp["status"] not in (200, 201):
            return _finish_failure(_passthrough(resp, tool="biz_draft_write"), link_key)
        payload = resp["payload"] if isinstance(resp["payload"], Mapping) else {}
        task_id = str(payload.get("task_id") or "")
        opened = True
        if not task_id:
            return _finish_failure(
                _error("upstream_error", "open did not return task_id", http_status),
                link_key,
            )

    body: dict[str, Any] = {
        "content": content,
        "source": source,
        "assemble": bool(assemble_flag),
    }
    if isinstance(output, Mapping):
        body["output"] = dict(output)
    if revision not in (None, ""):
        body["revision"] = revision
    link_key = f"{task_id}:{revision if revision not in (None, '') else 'next'}"
    if time.monotonic() > deadline:
        return _finish_failure(_error("timeout", "task timeout exceeded before draft"), link_key)
    request_key = f"mcp-draft-{digest[:24]}"
    session, call, join = _dsh_fields(_dsh)
    if source == "generated" and join == "exact" and call == f"{task_id}:r1" and not opened:
        operation = args_digest({"session": session, "call": call, "task": task_id})
        request_key = "mcp-initial-" + operation.removeprefix("sha256:")
    resp = request(
        "POST",
        f"/v1/scenarios/tasks/{quote(str(task_id), safe='')}/drafts",
        json_body=body,
        idempotency_key=request_key,
    )
    http_status, request_id = resp["status"], resp["request_id"]
    if resp["status"] != 200:
        return _finish_failure(_passthrough(resp, tool="biz_draft_write"), link_key)
    payload = resp["payload"] if isinstance(resp["payload"], Mapping) else {}
    resolved = payload.get("revision")
    if resolved in (None, ""):
        return _finish_failure(
            _error("upstream_error", "drafts did not return revision", http_status),
            link_key,
        )
    link_key = f"{task_id}:{resolved}"
    append_link(
        tool="biz_draft_write",
        idempotency_key=link_key,
        digest=digest,
        http_request_id=request_id,
        http_status=http_status,
        dsh=_dsh,
    )
    return _ok(
        "biz_draft_write",
        task_id=task_id,
        revision=int(resolved),
        idempotency_key=link_key,
        args_digest=digest,
        dedup_hit=bool(payload.get("dedup_hit")),
        artifact=payload.get("artifact"),
        validation=payload.get("validation"),
        content=payload.get("content", content),
        state=payload.get("state"),
        opened_task=opened,
        http_status=http_status,
        http_request_id=request_id,
        replay=bool(resp.get("replay")),
        join_kind=_dsh_fields(_dsh)[2],
    )


# ---------------------------------------------------------------------------
# 工具 3：biz_draft_validate（只读）
# ---------------------------------------------------------------------------
def _scenario_input_from_task(task_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    resp = request("GET", f"/v1/scenarios/tasks/{quote(str(task_id), safe='')}")
    if resp["status"] != 200 or not isinstance(resp["payload"], Mapping):
        return None, _passthrough(resp, tool="biz_draft_validate")
    return dict(resp["payload"].get("input") or {}), None


def _today_cn() -> str:
    """成文日期（中文）：只在校验 S2 装配结构时用，缺省取当天。"""
    try:
        from datetime import date

        from scenarios.real_generator import to_chinese_date

        return to_chinese_date(date.today())
    except Exception:  # noqa: BLE001 - 日期不可得时交给格式检查判失败，不伪造
        return ""


def biz_draft_validate(
    scenario: str = "",
    content: str = "",
    input: Any = None,
    output: Any = None,
    assemble: bool = True,
    task_id: str = "",
    request_id: str = "",
    date_cn: str = "",
    _dsh: Any = None,
) -> dict[str, Any]:
    """确定性校验（只读）：调用 `scenarios.validators`，不产生任何写。"""
    del _dsh
    key = str(scenario or "").strip().upper()
    if key and key not in SCENARIO_KEYS:
        return _error(
            "invalid_request", f"unknown scenario: {scenario!r}; allowed={list(SCENARIO_KEYS)}"
        )
    input_data = dict(input) if isinstance(input, Mapping) else None
    http_status = 0
    if task_id:
        fetched, failure = _scenario_input_from_task(task_id)
        if failure is not None:
            return failure
        http_status = 200
        if input_data is not None and input_data != fetched:
            return _error("invalid_request", "校验只使用当前任务的原始材料。请省略 input；材料不足时明确拒答。")
        input_data = fetched
    if key in ("S1", "S3"):
        if not isinstance(output, Mapping):
            return _error(
                "invalid_request",
                f"{key} validation needs `output` (structured model output with citations / decisions)",
            )
        if input_data is None:
            return _error("invalid_request", f"{key} validation needs `input`")
    if key == "S2" and input_data is None:
        return _error("invalid_request", "S2 validation needs `input`")
    if not key:
        if not str(content or "").strip():
            return _error(
                "invalid_request", "either scenario, or content for format_structure, is required"
            )
    rid = request_id or f"mcp-validate-{args_digest({'scenario': key, 'content': content})[:16]}"
    try:
        from scenarios import validators

        if key == "S1":
            result = validators.validate_s1(
                input_data or {},
                dict(output or {}),
                model_raw=str(content or ""),
                request_id=rid,
            )
        elif key == "S2":
            cn = str(date_cn or (input_data or {}).get("date_cn") or "")
            if not cn:
                cn = _today_cn()
            result = validators.validate_s2(
                input_data or {},
                str(content or ""),
                assemble=bool(assemble),
                date_cn=cn,
                model_raw=str(content or ""),
                request_id=rid,
            )
        elif key == "S3":
            result = validators.validate_s3(
                input_data or {},
                dict(output or {}),
                model_raw=str(content or ""),
                request_id=rid,
            )
        else:
            result = {"format": validators.format_structure(str(content or ""))}
    except Exception as exc:  # noqa: BLE001 - eval-v1 缺失/输入非法都要结构化返回
        name = type(exc).__name__
        code = "validator_unavailable" if "Validator" in name else "invalid_request"
        return _error(code, f"{name}: {exc}", http_status)
    validation = result.get("validation") if isinstance(result, Mapping) else None
    return _ok(
        "biz_draft_validate",
        read_only=True,
        scenario=key or None,
        http_status=http_status,
        validated=True,
        validation=validation if isinstance(validation, Mapping) else None,
        detail=result,
    )


# ---------------------------------------------------------------------------
# 工具 4：biz_draft_submit（写）
# ---------------------------------------------------------------------------
def biz_draft_submit(
    task_id: str = "",
    revision: int | None = None,
    _dsh: Any = None,
) -> dict[str, Any]:
    """提交审批（经网关 `biz.draft.submit`，幂等键 `{task}:{rev}:submit`）。"""
    digest = args_digest({"task_id": task_id, "revision": revision, "_dsh": _dsh})
    if not task_id:
        return _error("invalid_request", "task_id is required")
    http_status = 0
    request_id = ""
    if revision is None:
        view = request("GET", f"/v1/scenarios/tasks/{quote(str(task_id), safe='')}")
        http_status, request_id = view["status"], view["request_id"]
        if view["status"] != 200:
            append_link(
                tool="biz_draft_submit",
                idempotency_key=f"{task_id}:unknown:submit",
                digest=digest,
                http_request_id=request_id,
                http_status=http_status,
                dsh=_dsh,
            )
            return _passthrough(view, tool="biz_draft_submit")
        payload = view["payload"] if isinstance(view["payload"], Mapping) else {}
        revision = int(payload.get("current_revision") or 0)
    link_key = f"{task_id}:{revision}:submit"
    resp = request(
        "POST",
        f"/v1/scenarios/tasks/{quote(str(task_id), safe='')}/submit",
        json_body={"gateway": True},
        idempotency_key=f"mcp-submit-{digest[:24]}",
    )
    http_status, request_id = resp["status"], resp["request_id"]
    append_link(
        tool="biz_draft_submit",
        idempotency_key=link_key,
        digest=digest,
        http_request_id=request_id,
        http_status=http_status,
        dsh=_dsh,
    )
    if resp["status"] != 200:
        return _passthrough(resp, tool="biz_draft_submit")
    payload = resp["payload"] if isinstance(resp["payload"], Mapping) else {}
    return _ok(
        "biz_draft_submit",
        task_id=task_id,
        revision=int(revision or 0),
        idempotency_key=link_key,
        args_digest=digest,
        state=payload.get("state"),
        review_id=payload.get("review_id"),
        due_at=payload.get("due_at"),
        dedup_hit=bool(payload.get("dedup_hit")),
        http_status=http_status,
        http_request_id=request_id,
        join_kind=_dsh_fields(_dsh)[2],
    )


# ---------------------------------------------------------------------------
# 工具 5：biz_revision_revise（写）
# ---------------------------------------------------------------------------
def biz_revision_revise(
    task_id: str = "",
    content: str = "",
    new_revision: int | str | None = None,
    assemble: bool = True,
    output: Any = None,
    _dsh: Any = None,
) -> dict[str, Any]:
    """写新 revision（`source="revised"` → 网关工具 `biz.revision.revise`）。

    `output`（WP8/e199）：同 `biz_draft_write`，结构化事实与 markdown 正文分开。
    """
    digest = args_digest(
        {
            "task_id": task_id,
            "content": content,
            "new_revision": new_revision,
            "assemble": assemble,
            "output": output,
            "_dsh": _dsh,
        }
    )
    if not task_id:
        return _error("invalid_request", "task_id is required")
    if not str(content or "").strip():
        return _error("invalid_request", "content must be a non-empty string")
    # WP8（e199）：S2 工具层装配（同一 `validate_s2`）；非 S2 原样返回。
    # WP9（a2）：S1 标题归一（同一 `validate_s1`）；非 S1 / 已带标题原样返回。
    assemble_flag = bool(assemble)
    if assemble_flag:
        content, assemble_flag = _s2_assembled(
            content,
            task_id=task_id,
            scenario_key="",
            input_data=None,
            tool="biz_revision_revise",
        )
        content = _s1_titled(
            content,
            task_id=task_id,
            scenario_key="",
            input_data=None,
            output=output,
            tool="biz_revision_revise",
        )
        digest = args_digest(
            {
                "task_id": task_id,
                "content": content,
                "new_revision": new_revision,
                "assemble": assemble_flag,
                "output": output,
                "_dsh": _dsh,
            }
        )
    body: dict[str, Any] = {
        "content": content,
        "source": "revised",
        "assemble": bool(assemble_flag),
    }
    if isinstance(output, Mapping):
        body["output"] = dict(output)
    if new_revision not in (None, ""):
        body["revision"] = new_revision
    link_key = f"{task_id}:{new_revision if new_revision not in (None, '') else 'next'}"
    resp = request(
        "POST",
        f"/v1/scenarios/tasks/{quote(str(task_id), safe='')}/drafts",
        json_body=body,
        idempotency_key=f"mcp-revise-{digest[:24]}",
    )
    http_status, request_id = resp["status"], resp["request_id"]
    if resp["status"] == 200 and isinstance(resp["payload"], Mapping):
        resolved = resp["payload"].get("revision")
        if resolved not in (None, ""):
            link_key = f"{task_id}:{resolved}"
    append_link(
        tool="biz_revision_revise",
        idempotency_key=link_key,
        digest=digest,
        http_request_id=request_id,
        http_status=http_status,
        dsh=_dsh,
    )
    if resp["status"] != 200:
        return _passthrough(resp, tool="biz_revision_revise")
    payload = resp["payload"] if isinstance(resp["payload"], Mapping) else {}
    return _ok(
        "biz_revision_revise",
        task_id=task_id,
        revision=payload.get("revision"),
        idempotency_key=link_key,
        args_digest=digest,
        source=payload.get("source"),
        replay=bool(resp.get("replay")),
        dedup_hit=bool(payload.get("dedup_hit")),
        artifact=payload.get("artifact"),
        validation=payload.get("validation"),
        content=payload.get("content", content),
        state=payload.get("state"),
        http_status=http_status,
        http_request_id=request_id,
        join_kind=_dsh_fields(_dsh)[2],
    )


# ---------------------------------------------------------------------------
# 工具 6：biz_task_status（只读）
# ---------------------------------------------------------------------------
def biz_task_status(task_id: str = "", _dsh: Any = None) -> dict[str, Any]:
    """读任务状态（只读；不写 links、不产 journal）。

    B2A 起额外带 `allowed_tools`：按 `state` 派生的**可用写工具**（既有字段不动）。
    """
    del _dsh
    if not task_id:
        return _error("invalid_request", "task_id is required")
    resp = request("GET", f"/v1/scenarios/tasks/{quote(str(task_id), safe='')}")
    if resp["status"] != 200:
        return _passthrough(resp, tool="biz_task_status")
    payload = resp["payload"] if isinstance(resp["payload"], Mapping) else {}
    pending = payload.get("pending_review") or {}
    return _ok(
        "biz_task_status",
        read_only=True,
        task_id=task_id,
        state=payload.get("state"),
        current_revision=payload.get("current_revision"),
        final_revision=payload.get("final_revision"),
        pending_review_id=pending.get("id") if isinstance(pending, Mapping) else None,
        allowed_actions=payload.get("allowed_actions"),
        title=payload.get("title"),
        scenario_key=payload.get("scenario_key"),
        http_status=resp["status"],
        http_request_id=resp["request_id"],
        allowed_tools=allowed_tools(str(payload.get("state") or ""), has_task=True),
    )


# ---------------------------------------------------------------------------
# MCP 工具表：显式 inputSchema（含 `_dsh`）
# ---------------------------------------------------------------------------
_TASK_ID = {"type": "string", "description": "场景任务号（task-0001）"}
_DSH = {
    "type": "object",
    "description": (
        "DSH 会话/调用号：{session_id, call_id}。两者都给出才记 join_kind=exact；"
        "缺省或只给一半记 heuristic（不会静默当 exact）。"
    ),
    "properties": {
        "session_id": {"type": "string"},
        "call_id": {"type": "string"},
    },
    "additionalProperties": True,
}
_SCENARIO = {"type": "string", "enum": list(SCENARIO_KEYS)}
_INPUT = {"type": "object", "description": "场景输入（契约见 scenarios/contracts/<S>.schema.json）"}

INPUT_SCHEMAS: dict[str, dict[str, Any]] = {
    "biz_read_context": {
        "type": "object",
        "properties": {
            "task_id": {**_TASK_ID, "description": "给了就读任务详情；不给则读模板/样例/状态机"},
            "scenario": _SCENARIO,
            "include_samples": {"type": "boolean", "default": True},
            "_dsh": _DSH,
        },
        "additionalProperties": False,
    },
    "biz_draft_write": {
        "type": "object",
        "required": ["content"],
        "properties": {
            "content": {"type": "string", "minLength": 1, "maxLength": 200000},
            "task_id": {**_TASK_ID, "description": "给了就直接落稿；不给则先用 scenario+input 开任务"},
            "scenario": _SCENARIO,
            "input": {
                **_INPUT,
                "description": (
                    "只在「没有 task_id、要新开任务」时才给；任务已存在时不要传"
                    "（用 task_id 引用即可，内联长输入容易把 JSON 写坏）"
                ),
            },
            "title": {"type": "string", "maxLength": 255},
            "sla_hours": {"type": "number", "exclusiveMinimum": 0, "maximum": 720},
            "revision": {
                "type": ["integer", "string"],
                "description": "目标 revision；缺省/\"next\" → 当前 head+1（只有显式整数能靠幂等键去重）",
            },
            "source": {"type": "string", "enum": list(REVISION_SOURCES), "default": "generated"},
            "assemble": {"type": "boolean", "default": True},
            "output": {
                "type": ["object", "null"],
                "description": "S1 多项措施传 source_version/evidence_ids，由服务端装配引文；单项或拒答传 answer/citations/refused，S3 传 decisions",
            },
            "_dsh": _DSH,
        },
        "additionalProperties": False,
    },
    "biz_draft_validate": {
        "type": "object",
        "properties": {
            "scenario": _SCENARIO,
            "content": {"type": "string"},
            "input": _INPUT,
            "output": {
                "type": ["object", "null"],
                "description": "S1 与写工具一致：多项措施传 source_version/evidence_ids，其他答复传 answer/citations/refused；S3 传 decisions",
            },
            "assemble": {"type": "boolean", "default": True},
            "task_id": {**_TASK_ID, "description": "可选：从任务读 input（只读 GET）"},
            "request_id": {"type": "string"},
            "date_cn": {
                "type": "string",
                "description": "S2 成文日期（中文，如 二〇二六年十一月二十七日）；缺省取当天",
            },
            "_dsh": _DSH,
        },
        "additionalProperties": False,
    },
    "biz_draft_submit": {
        "type": "object",
        "required": ["task_id"],
        "properties": {
            "task_id": _TASK_ID,
            "revision": {"type": "integer", "minimum": 1, "description": "缺省则先 GET 读当前 head"},
            "_dsh": _DSH,
        },
        "additionalProperties": False,
    },
    "biz_revision_revise": {
        "type": "object",
        "required": ["task_id", "content"],
        "properties": {
            "task_id": _TASK_ID,
            "content": {"type": "string", "minLength": 1, "maxLength": 200000},
            "new_revision": {
                "type": ["integer", "string"],
                "description": "目标 revision；缺省/\"next\" → 当前 head+1",
            },
            "assemble": {"type": "boolean", "default": True},
            "output": {
                "type": ["object", "null"],
                "description": "S1 多项措施传 source_version/evidence_ids，由服务端装配引文；单项或拒答传 answer/citations/refused，S3 传 decisions",
            },
            "_dsh": _DSH,
        },
        "additionalProperties": False,
    },
    "biz_task_status": {
        "type": "object",
        "required": ["task_id"],
        "properties": {"task_id": _TASK_ID, "_dsh": _DSH},
        "additionalProperties": False,
    },
}

DESCRIPTIONS: dict[str, str] = {
    "biz_read_context": (
        "只读：给定 task_id 返回任务详情；不给则返回场景模板、要素样例、prompt 清单与人审"
        "状态机说明。两种成功返回都带 contract（业务铁律）与 allowed_tools"
        "（当前状态可用的写工具；修订轮只给 biz_revision_revise）。不产生任何业务写、"
        "不写 links、不产 journal。"
    ),
    "biz_draft_write": (
        "写：新建一版 draft.md（revision 缺省为当前 head+1）。**任务已存在时只传 task_id**"
        "（不要传 scenario/input/title/sla_hours；那是开新任务的入口，内联长输入容易把 "
        "JSON 写坏）。**状态前置（服务端 409）**：只在 draft 状态可用；rejected 请改用 "
        "biz_revision_revise，pending_review/approved/final 当前状态不可写。"
        "经网关执行（幂等键 {task}:{rev}），返回 artifact/validation/dedup_hit。"
    ),
    "biz_draft_validate": (
        "只读：确定性校验（validate_s1/validate_s2/validate_s3 或 format_structure）。"
        "不产生任何写、不写 links。给了 task_id 就由服务端读任务 input——**不要**再把整份 "
        "input 内联进参数（既费 token 也容易把 JSON 写坏）；参数必须是合法 JSON。"
    ),
    "biz_draft_submit": (
        "写：提交审批（幂等键 {task}:{rev}:submit），返回 state=pending_review 与 review_id。"
        "**状态前置（服务端 409）**：需有 revision 且最近一版 validation.ok=true；"
        "S1 还要求 citation_check.ok=true。提交人不能自审；未批准不能定稿。"
    ),
    "biz_revision_revise": (
        "写：在既有任务上写新 revision（source=revised，走 biz.revision.revise，"
        "幂等键 {task}:{rev}）。字段名是 `new_revision`。只传 task_id + content(+output)。"
        "**状态前置（服务端 409）**：只在 draft/rejected 可用；"
        "pending_review/approved/final 当前状态不可修订。"
    ),
    "biz_task_status": (
        "只读：返回任务状态/当前 revision/待审单/允许动作，以及 allowed_tools"
        "（按状态派生的可用写工具）。不写 links、不产 journal。"
    ),
}

HANDLERS: dict[str, Callable[..., dict[str, Any]]] = {
    "biz_read_context": biz_read_context,
    "biz_draft_write": biz_draft_write,
    "biz_draft_validate": biz_draft_validate,
    "biz_draft_submit": biz_draft_submit,
    "biz_revision_revise": biz_revision_revise,
    "biz_task_status": biz_task_status,
}

ALLOWED_ARGS: dict[str, frozenset[str]] = {
    name: frozenset(INPUT_SCHEMAS[name]["properties"]) for name in TOOL_NAMES
}


def dispatch(name: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """按名字调用处理器；未知参数/未知工具都返回结构化错误（不静默丢参数）。"""
    handler = HANDLERS.get(name)
    if handler is None:
        return _error("unknown_tool", f"unknown tool: {name!r}; allowed={list(TOOL_NAMES)}")
    args = dict(arguments or {})
    unknown = set(args) - set(ALLOWED_ARGS[name])
    if unknown:
        return _error(
            "invalid_arguments",
            f"unknown arguments for {name}: {sorted(unknown)}",
        )
    try:
        return handler(**args)
    except TypeError as exc:
        return _error("invalid_arguments", f"{name}: {exc}")
    except Exception as exc:  # noqa: BLE001 - 任何异常都要变成结构化失败
        return _error("internal", f"{type(exc).__name__}: {exc}")


# ---------------------------------------------------------------------------
# MCP 接线
# ---------------------------------------------------------------------------
server = Server(SERVER_NAME, version=SERVER_VERSION)


@server.list_tools()
async def _list_tools() -> list[types.Tool]:
    return [
        types.Tool(
            name=name,
            description=DESCRIPTIONS[name],
            inputSchema=INPUT_SCHEMAS[name],
        )
        for name in TOOL_NAMES
    ]


@server.call_tool()
async def _call_tool(name: str, arguments: dict[str, Any] | None) -> list[types.TextContent]:
    # 阻塞的 HTTP 调用挪到工作线程，stdio 事件循环保持可响应
    result = await anyio.to_thread.run_sync(dispatch, name, arguments)
    return [
        types.TextContent(
            type="text",
            text=json.dumps(result, ensure_ascii=False, sort_keys=True),
        )
    ]


async def _serve() -> None:
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )


def main() -> int:
    """启动入口：配置缺失 → 立即失败（退出码 2），不静默默认到生产端口。"""
    try:
        base = api_base()
        timeout_ms = task_timeout_ms()
        links = links_path()
    except ConfigError as exc:
        print(f"[{SERVER_NAME}] {exc}", file=sys.stderr)
        return 2
    links.parent.mkdir(parents=True, exist_ok=True)
    # stdout 是 JSON-RPC 通道：日志一律走 stderr
    print(
        f"[{SERVER_NAME}] api_base={base} links={links} task_timeout_ms={timeout_ms}",
        file=sys.stderr,
    )
    asyncio.run(_serve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
