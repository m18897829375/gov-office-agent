"""D3：`DSHGenerator` —— 用 DSH headless 会话（真实模型 + 业务 MCP 工具）生成场景产物。

与 `RealGenerator` 的区别
--------------------------
- `RealGenerator`：进程内直连 OpenAI 兼容接口，把模型文本交给 `validators` 落稿；
- `DSHGenerator`：**整个工具面都走 DSH**——模型在 DSH 会话里调 6 个业务 MCP 工具，
  真正写 `draft.md` 的是网关业务工具（`biz.draft.write` / `biz.revision.revise`），
  本模块只负责：开任务（`POST /v1/scenarios/tasks/open`）→ 拼 DSH prompt →
  `dsh.run_task` 跑一次 headless → 从 DSH 事件里解析 `task_id` → `GET` 读回
  committed revision → 组装 `GenerationResult(committed=True, task_id=…)`。

为什么 `committed=True`
-----------------------
写已经发生在 DSH 会话里（MCP → HTTP → 网关）。`ScenarioService.create()/revise()`
看到 `committed=True` 就**不再二次落稿**，直接回读组装，避免"一次生成两次写"
（旧的 `scenario.write_artifact` 行数必须为 0）。

失败口径
--------
DSH 非 0 / 超时 / 事件里拿不到 `task_id` / 读不到 revision → 一律 `GenerationError`
（API 映射 502）。**不 fallback 到 real/mock，也不伪造成功。**

`_dsh` 契约
-----------
prompt 里给模型一个会话令牌（`session_id`）与调用号（`call_id = "<task_id>:r<rev>"`），
要求**每一次写工具调用**都带 `_dsh={"session_id":…,"call_id":…}`。MCP 侧据此记
`mcp-links.ndjson` 的 `join_kind=exact` + `args_digest`；D4 的 exact join 依赖它。
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from typing import Any, Mapping

from gov_harness.models import text_digest

from dsh import run_task, setup_home
from scenarios.generator import (
    FIXTURES_DIR,
    FixtureGenerator,
    GenerationError,
    GenerationResult,
    normalize_scenario,
)
from scenarios.prompting import render_prompt

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POLICY = ROOT / "dsh" / "policy.dsh.rules.json"
DEFAULT_API_BASE_DEFAULT = "http://127.0.0.1:6017"


# ---------------------------------------------------------------------------
# WP13-B1：路径可移植（运行时侧）
# ---------------------------------------------------------------------------
# 原则：**只从环境变量或仓库相对路径派生**，不在本文件写死任何 `C:\Users\...`。
# `dsh/run_task.py`（SA-2B 负责）仍是唯一启动入口，其常量只作最后兜底。
#
# 环境变量一律用 `GOV_DSH_*` 前缀：裸 `DSH_HOME` / `DSH_PROFILE` 是**宿主 DSH 运行时
# 自己的**变量（例如本机 `DSH_HOME=C:\Users\ASUS\.dsh`、`DSH_PROFILE=desktop`），
# 若沿用同名，产品进程会把宿主 home 当业务 home 用 —— 会话 profile 直接找不到。
def _env(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


def resolve_dsh_home() -> Path:
    """DSH home：`$GOV_DSH_HOME` → 仓库相对 `dsh/dsh-home`。"""
    raw = _env("GOV_DSH_HOME")
    return Path(raw) if raw else (ROOT / "dsh" / "dsh-home")


def resolve_dsh_exe() -> str:
    """DSH 可执行文件：`$GOV_DSH_EXE` → `run_task.DEFAULT_EXE`（由 SA-2B 改造成可移植默认）。"""
    return _env("GOV_DSH_EXE") or str(run_task.DEFAULT_EXE)


def resolve_dsh_cli() -> str:
    """DSH cli.js：`$GOV_DSH_CLI` → `run_task.DEFAULT_CLI`（同上）。"""
    return _env("GOV_DSH_CLI") or str(run_task.DEFAULT_CLI)


def resolve_python() -> str:
    """业务 MCP 服务器的 Python：`$GOV_DSH_PYTHON` → 当前解释器（`sys.executable`）。"""
    return _env("GOV_DSH_PYTHON") or sys.executable


def resolve_api_base() -> str:
    """业务 API base：`$GOV_DSH_API_BASE` → `$GOV_ENGINE_BASE_URL` → 本机 6017。"""
    return (
        _env("GOV_DSH_API_BASE")
        or _env("GOV_ENGINE_BASE_URL")
        or DEFAULT_API_BASE_DEFAULT
    )


#: 兼容旧引用：模块级常量按**导入时**环境解析一次（测试/进程内换环境请用 `resolve_*`）。
DEFAULT_DSH_HOME = resolve_dsh_home()
DEFAULT_DSH_EXE = resolve_dsh_exe()
DEFAULT_DSH_CLI = resolve_dsh_cli()
DEFAULT_PYTHON = resolve_python()
DEFAULT_API_BASE = resolve_api_base()
MCP_TOOL_PREFIX = "mcp__business__"
WRITE_TOOLS = (
    "mcp__business__biz_draft_write",
    "mcp__business__biz_revision_revise",
    "mcp__business__biz_draft_submit",
)


# ---------------------------------------------------------------------------
# WP13-B1：失败/超时/状态冲突的显式错误类（API 层按 `api_code` 映射，不回退）
# ---------------------------------------------------------------------------
class DSHGenerationError(GenerationError):
    """DSH 会话失败（非 0 退出 / 事件里拿不到写入 / 读不回 revision）→ 502。"""

    api_code = "upstream_unavailable"
    reason = "dsh_session_failed"


class DSHTimeout(DSHGenerationError):
    """DSH 会话超时（`timed_out=true`）→ 504 `tool_timeout`。"""

    api_code = "tool_timeout"
    reason = "dsh_timeout"


class DSHStateConflict(DSHGenerationError):
    """DSH 与业务状态机的状态冲突（HTTP 409 / revision 已被占用）→ 409 `state_conflict`。"""

    api_code = "state_conflict"
    reason = "dsh_state_conflict"


def _status_error(status: int, message: str) -> GenerationError:
    """按 HTTP 状态码给出**显式**错误（409 → 冲突；408/504 → 超时；其余 → 502）。"""
    if int(status) == 409:
        return DSHStateConflict(message)
    if int(status) in (408, 504):
        return DSHTimeout(message)
    return DSHGenerationError(message)

#: 每一个写工具调用都必须带 `_dsh`（D4 的 exact join 依赖它）。
#: 注意：这一节放在 prompt **最后**（紧贴模型的下一次生成），因为场景 prompt 自带
#: "输出严格 JSON / 只写正文"这类措辞，模型会把它当成"本轮回复"，从而只说不做。
_CONTRACT_HEAD = """----

# 交付方式（优先级最高，覆盖上文任何"输出/只写正文/输出 JSON"的字面含义）

**你不是在对话里交作业，而是在一个受限的 DSH 会话里操作业务系统。**
上面要求你产出的"正文 / JSON"，必须作为参数放进下面这些**业务工具调用**里；
把正文写在本轮的聊天回复里 = **什么都没交付**（任务库里不会有任何 revision）。

正确的做法（模型必须照做）：

    ✅ 调 mcp__business__biz_draft_write，把正文放进参数字段 "content"
    ❌ 直接把正文写进本轮回复

## `content`（产物正文）与 `output`（结构化事实）必须分开

业务工具的 `content` 会被**原样写成 `draft.md`**，所以它必须是**人类可读的
markdown 正文**；场景 prompt 要求的严格 JSON 属于结构化事实，只能放 `output`。

| 场景 | `content`（draft.md 正文） | `output`（结构化 JSON） |
|---|---|---|
| S2 | 公文正文，纯 markdown 文本 | 可省略 |
| S1 | `answer_md`：答案正文 + “依据：”列表 | 场景 prompt 的完整 JSON（refused/answer/citations） |
| S3 | `minutes_md`：`# ` 开头的标题 + 议题/决议/待办三节 | 场景 prompt 的完整 JSON（topics/decisions/action_items/attendees） |

**禁止把整段 JSON 塞进 `content`**（首字符是左花括号的产物会被判为不可读）。

你只能使用下面 6 个业务工具（DSH 原生工具已全部禁用；工具名逐字使用）：

    mcp__business__biz_read_context
    mcp__business__biz_draft_write
    mcp__business__biz_draft_validate
    mcp__business__biz_draft_submit
    mcp__business__biz_revision_revise
    mcp__business__biz_task_status

## 本会话给定的参数（逐字复制，禁止改写、禁止编造）

    task_id  = "{task_id}"
    revision = {revision}
    assemble = {assemble}
    _dsh     = {{"session_id": "{token}", "call_id": "{call_id}"}}

`_dsh` 必须出现在**每一次**写工具调用（`biz_draft_write` / `biz_revision_revise` /
`biz_draft_submit`）的参数里，值逐字复制上面的令牌；缺了它审计链就断。

## 必须按顺序真的调用工具（禁止只描述、禁止跳过、禁止合并成一次回复）

{steps}

## 禁止

- 禁止调用上面 6 个之外的任何工具：**不存在** `biz_finalize` / `finalize` 工具；
  定稿只能由人工批准后经 HTTP 完成，你不要尝试。
- 禁止编造文件路径、禁止声称"已保存到 xxx.md"、禁止写任何本地文件。
- 禁止伪造工具返回值；只依据工具的**真实**返回继续。

## 收尾

全部步骤完成后，本轮回复**只输出一行**：`DONE`
（不要解释、不要 Markdown、不要复述正文、不要总结）。
"""

_INITIAL_STEPS = """1. 调 `mcp__business__biz_read_context`：参数 `{{"scenario": "{scenario}"}}`。
2. 按上面的"产出要求"把正文写出来（先在心里/工具参数里成形，**不要**发在回复里）：
   - S2 → `content` = 公文正文（markdown 文本）；
   - S1 → `content` = `answer_md`：先写答案段落，再写"依据："加引用列表；
   - S3 → `content` = `minutes_md`：`# <会议纪要标题>` 标题 + "一、议题 / 二、决议 /
     三、待办事项" 三节；
   - S1/S3 的结构化 JSON（场景 prompt 那套）放 `output`，**不要**放进 `content`。
3. 调 `mcp__business__biz_draft_write`：
   `{{"task_id": "{task_id}", "revision": {revision}, "assemble": {assemble},
     "source": "generated", "content": "<第 2 步的 markdown 正文>",
     "output": <第 2 步的结构化 JSON；S2 可省略>, "_dsh": {{...}}}}`
4. 调 `mcp__business__biz_draft_validate` 自检（把真实 `validation` 记下来即可，
   **不要**因为 `ok=false` 就重写；人工审核会驳回并给意见）：
{validate_args}
5. 调 `mcp__business__biz_draft_submit`：
   `{{"task_id": "{task_id}", "revision": {revision}, "_dsh": {{...}}}}`
6. 本轮回复只输出一行 `DONE`。"""

_REVISE_STEPS = """0. **硬约束：本轮禁止调用 `biz_draft_write`。** 它是"新建初稿"，会把本轮写成
   `source=generated` 的新版本，导致 `reject → revise` 链断掉（D3 断言 1 要求
   `source=revised`）。本轮唯一允许的写工具是 `biz_revision_revise`，提交用
   `biz_draft_submit`；若一次 `biz_revision_revise` 因状态冲突失败，**不要**改用
   `biz_draft_write`，改为重新 `biz_task_status` 后按最新 revision 再调用一次。
1. 调 `mcp__business__biz_task_status`：参数 `{{"task_id": "{task_id}"}}`，
   读出任务状态与最近一次**驳回意见**（在上文的"审核意见"一节里也有）。
2. 按审核意见修订正文（只改被指出的问题，其余尽量保持），得到新的 content：
   - S2 → `content` = 修订后的公文正文；
   - S1 → `content` = `answer_md`（答案正文 + "依据："列表）；
   - S3 → `content` = `minutes_md`（`# ` 标题 + 议题/决议/待办三节）；
   - S1/S3 的结构化 JSON 放 `output`，**不要**放进 `content`。
3. 调 `mcp__business__biz_revision_revise`：
   `{{"task_id": "{task_id}", "new_revision": {revision}, "assemble": {assemble},
     "content": "<第 2 步修订后的 markdown 正文>",
     "output": <第 2 步的结构化 JSON；S2 可省略>, "_dsh": {{...}}}}`
4. 调 `mcp__business__biz_draft_validate` 自检：
{validate_args}
5. 调 `mcp__business__biz_draft_submit`：
   `{{"task_id": "{task_id}", "revision": {revision}, "_dsh": {{...}}}}`
6. 本轮回复只输出一行 `DONE`。"""

_VALIDATE_S2 = """   `{{"scenario": "S2", "task_id": "{task_id}", "content": "<与上面完全相同的正文>",
     "assemble": {assemble}, "_dsh": {{...}}}}`"""
_VALIDATE_JSON = """   `{{"scenario": "{scenario}", "task_id": "{task_id}",
     "content": "<与上面 content 完全相同的 markdown 正文>",
     "output": <与上面 output 完全相同的结构化 JSON>, "_dsh": {{...}}}}`"""


def _tool_json(result: Any) -> dict[str, Any] | None:
    """把 DSH `tool_result.result` 归一成 MCP 返回的那个 dict。

    DSH 的 `result` 可能是：JSON 字符串、`[{"type":"text","text":"<json>"}]`
    这样的内容块数组、或已经是对象。任何一种都要能取到，取不到返回 None。
    """
    payload = result
    if isinstance(payload, str):
        text = payload.strip()
        if not text:
            return None
        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            return None
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, Mapping) and item.get("type") == "text":
                parsed = _tool_json(item.get("text"))
                if parsed is not None:
                    return parsed
            elif isinstance(item, str):
                parsed = _tool_json(item)
                if parsed is not None:
                    return parsed
        return None
    if isinstance(payload, Mapping):
        return dict(payload)
    return None


def tool_results(
    events: list[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """把 `tool_call` + `tool_result` 按 `callId` 对齐，返回写工具的真实返回。

    返回行：`{"tool","call_id","status","payload","ok"}`；只保留**能解析出 dict**
    的结果（这是 MCP 业务工具的口径：TextContent 里是 JSON）。
    """
    names: dict[str, str] = {}
    rows: list[dict[str, Any]] = []
    for event in events:
        kind = str(event.get("type") or "")
        if kind == "tool_call":
            names[str(event.get("callId") or "")] = str(event.get("tool") or "")
        elif kind == "tool_result":
            call_id = str(event.get("callId") or "")
            tool = names.get(call_id, "")
            payload = _tool_json(event.get("result"))
            rows.append(
                {
                    "tool": tool,
                    "call_id": call_id,
                    "status": event.get("status"),
                    "ok": bool(payload.get("ok")) if isinstance(payload, Mapping) else None,
                    "payload": payload,
                }
            )
    return rows


def _write_tool_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if any(name in str(row.get("tool") or "") for name in ("biz_draft_write", "biz_revision_revise"))
        and isinstance(row.get("payload"), Mapping)
    ]


def find_task_id(rows: list[dict[str, Any]]) -> str:
    """从写工具的 `tool_result` 里取 `task_id`（取最后一个真实返回的）。"""
    for row in reversed(_write_tool_rows(rows)):
        payload = row.get("payload") or {}
        if payload.get("ok") is False:
            continue
        task_id = str(payload.get("task_id") or "").strip()
        if task_id:
            return task_id
    return ""


class DSHGenerator:
    """DSH headless 生成器（实现 `ScenarioGenerator` 协议）。"""

    def __init__(
        self,
        client: Any,
        *,
        run_dir: str | Path,
        api_base: str | None = None,
        python_exe: str | Path | None = None,
        dsh_exe: str | Path | None = None,
        dsh_cli: str | Path | None = None,
        profile: str = "biz",
        dsh_home: str | Path | None = None,
        timeout_s: float = 180,
        session_tag: str = "",
        api_key: str = "clerk-key",
        fixtures_dir: str | Path | None = None,
        policy_path: str | Path = DEFAULT_POLICY,
        ensure_home: bool = True,
        dsh_version: str | None = None,
        runner: Any = None,
    ) -> None:
        self._client = client
        # WP9（a2）：`run_dir` 必须是**绝对路径**。L1/L2 插件的审计路径
        # （`GOV_EXEC_AUDIT_PATH` / `GOV_APPROVAL_AUDIT_PATH`）由本类拼成后交给
        # DSH 子进程，而子进程的 cwd 是仓库**父目录**（`run_task.DEFAULT_CWD`），
        # 相对路径会在那里解析成不存在的目录 → 插件 `appendFileSync` 抛 ENOENT 被
        # 自己 catch 掉 → 审计文件静默消失（E199：`kind[approval]=0` 的真因）。
        self.run_dir = Path(run_dir).resolve()
        # WP13-B1：路径全部来自环境变量/仓库相对路径（见模块头 `resolve_*`），
        # 不写死宿主机绝对路径；显式传参优先，其次读当前进程环境。
        self.api_base = str(api_base or resolve_api_base()).rstrip("/")
        self.python_exe = str(python_exe or resolve_python())
        self.dsh_exe = str(dsh_exe or resolve_dsh_exe())
        self.dsh_cli = str(dsh_cli or resolve_dsh_cli())
        self.profile = str(profile)
        self.dsh_home = Path(dsh_home or resolve_dsh_home())
        self.timeout_s = float(timeout_s)
        self.session_tag = str(session_tag or "")
        self.api_key = str(api_key or "clerk-key")
        self.fixtures = FixtureGenerator(fixtures_dir or FIXTURES_DIR)
        self.policy_path = Path(policy_path)
        self.sessions: list[dict[str, Any]] = []
        self._seq = 0
        self._version = dsh_version
        # 测试注入点：默认用 `dsh.run_task.run`（真实子进程）
        self._runner = runner or run_task.run
        if ensure_home:
            setup_home.setup(self.dsh_home)

    # ------------------------------------------------------------------
    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"}

    def _token(self, scenario_key: str, stage: str) -> str:
        self._seq += 1
        tag = (self.session_tag or "dsh").replace(" ", "-")
        return f"dshtok-{tag}-{scenario_key}-{stage}-{self._seq}"

    def _label(self, scenario_key: str, stage: str) -> str:
        return f"{scenario_key}-{stage}-{self._seq:02d}"

    def _env(self) -> dict[str, str]:
        """DSH 子进程 env：L1/L2 插件 + MCP 业务服务器（全部落在本 run_dir 的证据里）。"""
        return {
            "GOV_POLICY_JSON": str(self.policy_path),
            "GOV_SUBJECT_JSON": json.dumps(
                {
                    "roles": ["clerk"],
                    "clearance": "public",
                    "tenant_id": "t1",
                    "user_id": "clerk-01",
                },
                ensure_ascii=False,
            ),
            "GOV_EXEC_AUDIT_PATH": str(self.run_dir / "exec-audit.ndjson"),
            "GOV_MAX_TOOL_CALLS": "50",
            "GOV_MAX_DENIES": "8",
            "GOV_APPROVAL_POLICY_JSON": str(self.policy_path),
            "GOV_APPROVAL_AUDIT_PATH": str(self.run_dir / "approval-audit.ndjson"),
            "GOV_APPROVAL_TIMEOUT_MS": "3000",
            "GOV_APPROVAL_MODE": "ask",
            "GOV_DEFER_APPROVAL": "1",
            "DSH_BIZ_API_BASE": self.api_base,
            "DSH_BIZ_API_KEY": self.api_key,
            "DSH_BIZ_RUN_DIR": str(self.run_dir / "business-mcp"),
            "DSH_BIZ_LINKS_PATH": str(self.run_dir / "mcp-links.ndjson"),
            "DSH_BIZ_TASK_TIMEOUT_MS": "60000",
        }

    # ------------------------------------------------------------------
    # HTTP（只用 GET/POST + headers/json，httpx 与 TestClient 都兼容）
    # ------------------------------------------------------------------
    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        headers = dict(self.headers)
        headers["X-Request-Id"] = f"dshgen-{uuid.uuid4().hex[:12]}"
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        else:
            headers["Idempotency-Key"] = f"dshgen-{uuid.uuid4().hex[:12]}"
        kwargs: dict[str, Any] = {"headers": headers}
        if json_body is not None:
            kwargs["json"] = dict(json_body)
        response = self._client.request(method, path, **kwargs) if hasattr(
            self._client, "request"
        ) else getattr(self._client, method.lower())(path, **kwargs)
        try:
            payload = response.json()
        except Exception as exc:  # noqa: BLE001 - 非 JSON 响应按失败处理
            raise GenerationError(
                f"{method} {path} returned non-JSON ({response.status_code}): "
                f"{str(getattr(response, 'text', ''))[:300]}"
            ) from exc
        if not isinstance(payload, dict):
            raise GenerationError(f"{method} {path} returned non-object JSON")
        return int(response.status_code), payload

    def _open_task(self, scenario_key: str, input_data: Mapping[str, Any]) -> str:
        status, payload = self._request(
            "POST",
            "/v1/scenarios/tasks/open",
            json_body={"scenario": scenario_key, "input": dict(input_data)},
            idempotency_key=f"{self.session_tag or 'dshgen'}-{scenario_key}-{uuid.uuid4().hex[:10]}",
        )
        if status not in (200, 201):
            raise _status_error(
                status,
                f"POST /v1/scenarios/tasks/open -> {status}: "
                f"{json.dumps(payload, ensure_ascii=False)[:400]}",
            )
        task_id = str(payload.get("task_id") or "").strip()
        if not task_id:
            raise DSHGenerationError(
                "POST /v1/scenarios/tasks/open returned no task_id"
            )
        return task_id

    def _task(self, task_id: str) -> dict[str, Any]:
        status, payload = self._request("GET", f"/v1/scenarios/tasks/{task_id}")
        if status != 200:
            raise _status_error(
                status,
                f"GET /v1/scenarios/tasks/{task_id} -> {status}: "
                f"{json.dumps(payload, ensure_ascii=False)[:400]}",
            )
        return payload

    def _revision(self, task_id: str, revision: int) -> dict[str, Any]:
        status, payload = self._request(
            "GET", f"/v1/scenarios/tasks/{task_id}/revisions/{int(revision)}"
        )
        if status != 200:
            raise _status_error(
                status,
                f"GET revision {revision} of {task_id} -> {status}: "
                f"{json.dumps(payload, ensure_ascii=False)[:400]}",
            )
        if not isinstance(payload.get("content"), str) or not str(payload["content"]).strip():
            raise DSHGenerationError(
                f"revision {revision} of {task_id} has empty content"
            )
        return payload

    # ------------------------------------------------------------------
    def prompt_for(
        self,
        *,
        scenario_key: str,
        input_data: dict[str, Any],
        stage: str,
        task_id: str,
        revision: int,
        assemble: bool,
        token: str,
        call_id: str,
        feedback: str | None = None,
        previous: Mapping[str, Any] | None = None,
    ) -> tuple[str, Any]:
        """拼 DSH prompt：复用 `render_prompt` 的场景产出要求 + 工具调用硬约束。"""
        key = normalize_scenario(scenario_key)
        rendered = render_prompt(
            key,
            input_data,
            feedback=feedback,
            previous=dict(previous or {}) or None,
            stage=stage,
        )
        assemble_literal = "true" if assemble else "false"
        validate_block = (
            _VALIDATE_S2.format(task_id=task_id, assemble=assemble_literal)
            if key == "S2"
            else _VALIDATE_JSON.format(scenario=key, task_id=task_id)
        )
        steps_template = _INITIAL_STEPS if stage == "initial" else _REVISE_STEPS
        steps = steps_template.format(
            scenario=key,
            task_id=task_id,
            revision=int(revision),
            assemble=assemble_literal,
            validate_args=validate_block,
        )
        contract = _CONTRACT_HEAD.format(
            task_id=task_id,
            revision=int(revision),
            assemble=assemble_literal,
            token=token,
            call_id=call_id,
            steps=steps,
        )
        prompt = (
            "# 场景任务与产出要求（正文按此生成）\n\n"
            + rendered.text
            + "\n\n"
            + contract
        )
        return prompt, rendered

    # ------------------------------------------------------------------
    def _run_dsh(
        self,
        *,
        prompt: str,
        label: str,
        stage: str,
        scenario_key: str,
        task_id: str,
        token: str,
        call_id: str,
        revision: int,
        assemble: bool,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
        result = self._runner(
            prompt,
            run_dir=self.run_dir,
            task_id=label,
            timeout_s=self.timeout_s,
            extra_env=self._env(),
            meta_extra={
                "_dsh": {"session_id": token, "call_id": call_id},
                "stage": stage,
                "scenario": scenario_key,
                "business_task_id": task_id,
                "target_revision": int(revision),
                "assemble": bool(assemble),
                "contract_tool_prefix": MCP_TOOL_PREFIX,
                "write_tools": list(WRITE_TOOLS),
            },
            profile=self.profile,
            dsh_home=self.dsh_home,
            exe=self.dsh_exe,
            cli=self.dsh_cli,
        )
        events = list(result.get("events") or [])
        rows = tool_results(events)
        session = {
            "task_id": task_id,
            "run_label": label,
            "stage": stage,
            "scenario": scenario_key,
            "exit_code": result.get("exit_code"),
            "timed_out": bool(result.get("timed_out")),
            "event_lines": result.get("event_lines", len(events)),
            "events": len(events),
            "tool_calls": result.get("tool_calls", sum(1 for e in events if e.get("type") == "tool_call")),
            "session_id": result.get("session_id"),
            "elapsed_s": result.get("elapsed_s"),
            "events_path": result.get("events_path"),
            "session_path": result.get("session_path"),
            "prompt_path": result.get("prompt_path"),
            "meta_path": result.get("meta_path"),
            "session_locate_error": result.get("session_locate_error"),
        }
        self.sessions.append(session)
        return result, events, rows

    def _finish(
        self,
        *,
        result: Mapping[str, Any],
        rows: list[dict[str, Any]],
        expected_task_id: str,
        rendered: Any,
        prompt: str,
        stage: str = "",
    ) -> GenerationResult:
        label = str(result.get("meta_path") or result.get("events_path") or "")
        if result.get("timed_out"):
            raise DSHTimeout(
                f"DSH run timed out after {self.timeout_s}s (evidence: {label}); "
                "no committed revision is trusted"
            )
        exit_code = result.get("exit_code")
        if exit_code != 0:
            raise DSHGenerationError(
                f"DSH run failed with exit_code={exit_code} (evidence: {label}); "
                f"stderr tail: {str(result.get('stderr_tail') or '')[-600:]}"
            )
        task_id = find_task_id(rows)
        if not task_id:
            raise DSHGenerationError(
                "DSH events contain no biz_draft_write/biz_revision_revise tool_result "
                f"with task_id (evidence: {label})"
            )
        if expected_task_id and task_id != expected_task_id:
            raise DSHGenerationError(
                f"DSH wrote to task {task_id} but the generator opened {expected_task_id}"
            )
        view = self._task(task_id)
        head = view.get("head") or {}
        revision = int(head.get("revision") or 0)
        if revision < 1:
            raise DSHGenerationError(
                f"task {task_id} has no committed revision after DSH run"
            )
        detail = self._revision(task_id, revision)
        content = str(detail.get("content") or "")
        output = detail.get("output")
        validation = detail.get("validation")
        # 只读工具不产 tool_calls（E172），因此这里用 DSH 会话号做 request_id 口径。
        request_id = f"dsh-{result.get('session_id') or 'session-unknown'}"
        return GenerationResult(
            content=content,
            output=dict(output) if isinstance(output, Mapping) else {},
            validation=(
                dict(validation)
                if isinstance(validation, Mapping)
                else {
                    "ok": False,
                    "issues": [
                        {
                            "code": "validation_unavailable",
                            "message": "committed revision has no validation record",
                            "field": "validation",
                        }
                    ],
                }
            ),
            request_id=request_id,
            prompt_version=rendered.version,
            prompt_fingerprint=text_digest(prompt),
            model="dsh",
            mock=False,
            committed=True,
            task_id=task_id,
            # WP13-B1：任务 ↔ 会话绑定（真实 DSH 会话号 + 阶段 + profile）
            session_id=str(result.get("session_id") or ""),
            session_stage=str(stage or ""),
            session_profile=self.profile,
        )

    # ------------------------------------------------------------------
    def generate(
        self,
        *,
        scenario_key: str,
        input_data: dict[str, Any],
        stage: str,
        assemble: bool = True,
        feedback: str | None = None,
        previous: dict[str, Any] | None = None,
    ) -> GenerationResult:
        key = normalize_scenario(scenario_key)
        if not isinstance(input_data, dict) or not input_data:
            raise GenerationError("input_data must be a non-empty object")
        token = self._token(key, stage)
        label = self._label(key, stage)

        if stage == "initial":
            task_id = self._open_task(key, input_data)
            revision = 1
        elif stage == "revise":
            task_id = str((previous or {}).get("task_id") or "").strip()
            if not task_id:
                raise GenerationError(
                    "revise stage requires previous['task_id'] (ScenarioService must pass it)"
                )
            view = self._task(task_id)
            revision = int(view.get("current_revision") or 0) + 1
        else:
            raise GenerationError(f"unsupported stage: {stage!r}")

        call_id = f"{task_id}:r{revision}"
        prompt, rendered = self.prompt_for(
            scenario_key=key,
            input_data=input_data,
            stage=stage,
            task_id=task_id,
            revision=revision,
            assemble=bool(assemble),
            token=token,
            call_id=call_id,
            feedback=feedback,
            previous=previous,
        )
        result, _events, rows = self._run_dsh(
            prompt=prompt,
            label=label,
            stage=stage,
            scenario_key=key,
            task_id=task_id,
            token=token,
            call_id=call_id,
            revision=revision,
            assemble=bool(assemble),
        )
        return self._finish(
            result=result,
            rows=rows,
            expected_task_id=task_id,
            rendered=rendered,
            prompt=prompt,
            stage=stage,
        )

    # ------------------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        return {
            "kind": "dsh",
            "model": "dsh/moe-a3b",
            "mock": False,
            "profile": self.profile,
            "api_base": self.api_base,
            "dsh_version": self.dsh_version(),
            "dsh_home": str(self.dsh_home),
            "dsh_exe": self.dsh_exe,
            "timeout_s": self.timeout_s,
            "tool_surface": [
                "mcp__business__biz_read_context",
                "mcp__business__biz_draft_write",
                "mcp__business__biz_draft_validate",
                "mcp__business__biz_draft_submit",
                "mcp__business__biz_revision_revise",
                "mcp__business__biz_task_status",
            ],
            "note": (
                "DSH headless 生成器：模型在隔离 profile（只挂业务 MCP + L1/L2）里"
                "自己调工具落稿；committed=True，服务端不再二次落稿。"
            ),
        }

    def dsh_version(self) -> str:
        if self._version is None:
            self._version = _probe_version(self.dsh_exe, self.dsh_cli)
        return str(self._version)

    def samples(self, scenario_key: str) -> dict[str, Any]:
        return self.fixtures.samples(scenario_key)


def _probe_version(exe: str, cli: str) -> str:
    """`--version` 探一次（安装版的 `version` 文件是 Electron 版本，不是 DSH 版本）。"""
    import os
    import subprocess

    env = dict(os.environ)
    env["ELECTRON_RUN_AS_NODE"] = "1"
    try:
        proc = subprocess.run(  # noqa: S603 - 固定 exe/cli
            [str(exe), "--expose-internals", str(cli), "--version"],
            capture_output=True,
            env=env,
            timeout=60,
            creationflags=run_task.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    text = proc.stdout.decode("utf-8", errors="replace").strip()
    return text.splitlines()[-1].strip() if text else "unknown"


__all__ = [
    "DEFAULT_API_BASE",
    "DEFAULT_DSH_CLI",
    "DEFAULT_DSH_EXE",
    "DEFAULT_DSH_HOME",
    "DEFAULT_POLICY",
    "DEFAULT_PYTHON",
    "DSHGenerator",
    "DSHGenerationError",
    "DSHStateConflict",
    "DSHTimeout",
    "MCP_TOOL_PREFIX",
    "WRITE_TOOLS",
    "find_task_id",
    "resolve_api_base",
    "resolve_dsh_cli",
    "resolve_dsh_exe",
    "resolve_dsh_home",
    "resolve_python",
    "tool_results",
]
