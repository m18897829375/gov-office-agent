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

B2B：任务书不再写编号步骤脚本
-----------------------------
B2A 的实测证据是：任务书把工具顺序写死、并禁止"6 个之外的工具"时，模型 32 次工具调用
里 **0 次** `skill`——技能在上下文里只是背景知识。B2B 因此把 `_INITIAL_STEPS` /
`_REVISE_STEPS` 整段删掉，任务书只给**意图级**指令：

1. 调 `skill` 载入本场景岗位技能（一次）；
2. 调 `biz_read_context` 读 `contract` / `allowed_tools`（当前状态可用的写工具）；
3. 之后由模型自己决定工具顺序；修订轮只能 `biz_revision_revise`（服务端 409 强制）。

"能不能写、该用哪个写工具"不再靠 prompt 记性：状态前置在服务端
（`scenarios/business_tools.py` 的 `_assert_can_write` / `_assert_can_submit`），
提示词只解释口径与禁止项。这样换模型/换措辞不会改变"驳回→修订"的证据链。
"""

from __future__ import annotations

import json
import os
import re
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

#: 每个场景对应的岗位技能（技能名逐字取自 `dsh/skills/<name>/SKILL.md` 的 frontmatter）。
#: B2B：任务书只说"加载哪个技能"，技能正文才是"什么算合规"的知识来源。
SKILL_BY_SCENARIO: dict[str, str] = {
    "S1": "s1-policy-qa",
    "S2": "s2-doc-draft",
    "S3": "s3-minutes",
}

#: 阶段说明：只回答"这一轮是新稿还是修订"，不规定任何调用顺序。
_STAGE_BLOCKS: dict[str, str] = {
    "initial": (
        "本轮是 **initial（新任务初稿）**：落稿用 `biz_draft_write`（新建初稿）。"
    ),
    "revise": (
        "本轮是 **revise（被驳回后的修订轮）**：只能改既有任务的新 revision，落稿用\n"
        "`biz_revision_revise`；**不要**用 `biz_draft_write` 新建初稿（那会把这一轮写成\n"
        "重新生成，驳回→修订的证据链就断了；服务端也会 409 拒绝）。只改被指出的问题，\n"
        "其余尽量保持。"
    ),
}

#: 交付契约（B2B：意图级）。只写"在哪交、先取什么、哪些不许做、交付到哪一步"，
#: 不写"第 1 步调 X、第 2 步调 Y"那种编号脚本——工具顺序归模型，状态约束归服务端。
#: 注意：本串用 `.format(...)` 渲染，字面花括号必须写成 `{{` / `}}`。
_CONTRACT_HEAD = """----

# 交付方式（优先级最高，覆盖上文任何"输出/只写正文/输出 JSON"的字面含义）

**你不是在对话里交作业，而是在一个受限的 DSH 会话里操作业务系统。**
上面要求你产出的"正文 / JSON"，必须作为参数放进**业务工具调用**里；
把正文写在本轮的聊天回复里 = **什么都没交付**（任务库里不会有任何 revision）。

## 先取岗位知识与工具面（各一次；之后由你自己决定顺序）

- 技能：调 `skill`，`name = "{skill}"`。技能是**知识**（检查单、禁区、驳回原因码、
  口径），不含执行顺序。
- 上下文：调 `mcp__business__biz_read_context`（带 `task_id`），读 `contract`（业务铁律）
  与 `allowed_tools`（当前状态下可用的**写**工具，按人审状态机派生）。
- 先落稿还是先校验、要不要重读状态、何时提交，由你按 `allowed_tools` 与工具的真实返回
  决定；本任务书**不给编号步骤**。
- 工具参数必须是**合法 JSON**；引用任务用 `task_id`——`biz_draft_validate` 带 `task_id`
  时服务端自己读任务输入，**不要**把整份 `input` 再内联一遍（既费 token，也容易把
  JSON 写坏、被 DSH 判成 `MALFORMED_RESPONSE`）。修订工具的字段名是 `new_revision`
  （不是 `revision`）。

## 契约（硬约束，人审按它判）

- **AI 只起草。** 审核、批准、定稿、对外答复都由人做；工具面里**没有**
  `biz_finalize` / `approve` 这类工具，不要尝试，也不要声称"已定稿/已发送"。
- **不得编造。** 文号、条款、数字、金额、电话、时限、人名、机关名只能来自要素表或给定
  材料；明确要求引用而材料不足时标“依据待补”，保存草稿。
- **不得绕开业务工具。** 没有 shell、没有联网、没有本地文件写入；不要伪造工具返回值。
- **S1**：校验只传 task_id 和 output，不传 input。若文档没有问题所问金额或处罚规定，
  直接起草拒答，refused=true，citations=[]，refusal_reason 说明缺少的规定。禁止为自检新增文档。
  `quote` 必须是指定条款里**逐字连续**的片段、`article` 写文档里真实存在的条号、
  遇到多项措施，逐项写“一是原句。二是原句。”。每项只摘一条材料原句，输出对应
  citations（同一条款也可引多次）；不得另加效果推断、重复结论或无引文导语。
  `doc_id` 只能取输入文档；不可答就 `refused=true` 拒答并说明缺什么；不写文档外知识，
  不宣称"准确率/置信度"。
- **S2**：只写正文；标题、主送、落款、成文日期、联系方式块由装配器生成；正文里不得出现
  "联系人："/"联系电话："或任何电话号码。
- **S3**：决议逐条人工确认；`owner` 必须逐字来自参会名单；期限必须可解析成日期，
  不能解析就写"待定"交人工，不要猜。

## 本轮参数（逐字使用，不要改写、不要编造）

    task_id  = "{task_id}"
    revision = {revision}
    stage    = "{stage}"
    assemble = {assemble}
    _dsh     = {{"session_id": "{token}", "call_id": "{call_id}"}}

`_dsh` 必须出现在**每一次**写工具调用（`biz_draft_write` / `biz_revision_revise` /
`biz_draft_submit`）的参数里，值逐字复制上面的令牌；缺了它审计链就断。

**任务已经由平台建好（`task_id` 就是上面这个）**：所有业务工具都只用 `task_id` 引用任务，
不要把 `scenario` / `input` / `title` / `sla_hours` 传进写工具（那是"新开任务"的入口，
本会话不需要），也不要从 `biz_read_context` 的返回里把整段输入/正文再抄进参数——
工具参数越长越容易写坏成非法 JSON，DSH 会直接判 `MALFORMED_RESPONSE` 终止会话。
`biz_read_context` 只看 `state` / `current_revision` / `contract` / `allowed_tools`。

## 这一轮是新稿还是修订

{stage_block}

{instruction_block}{materials_block}## 写入什么：`content`（产物正文）与 `output`（结构化事实）分开

业务工具的 `content` 通常就是可读的 draft.md。S1 来源句选择模式由服务端装配正文；
场景 prompt 要求的严格 JSON 属于结构化事实，只能放 `output`。

| 场景 | `content`（draft.md 正文） | `output`（结构化 JSON） |
|---|---|---|
| S2 | 公文正文，纯 markdown 文本 | 可省略 |
| S1 | 多项措施可填“依据所选来源句起草”；其他答复填可读正文 | 有索引的多项措施填 refused=false、source_version、evidence_ids。单项答复或拒答沿用 refused/answer/citations |
| S3 | `minutes_md`：`# ` 开头的标题 + 议题/决议/待办三节 | 场景 prompt 的完整 JSON（topics/decisions/action_items/attendees） |

**禁止把整段 JSON 塞进 `content`**（首字符是左花括号的产物会被判为不可读）。

## 交付到哪一步

- 真实落稿后**提交审批**（`biz_draft_submit`）。提交的前置由服务端强制：最近一版必须有
  确定性校验结果且 `validation.ok = true`；**校验不通过就不要提交**，把这一版留给人工审核。
- 提交前可以（也建议）用 `biz_draft_validate` 自检一次：它是只读的确定性输入，不是判分；
  `ok=false` 时按问题修稿，**不要**为了让分数好看改事实或补编造要素。
- 服务端返回 409 时照它的说法做（通常是"当前状态不可写：修订请用 `biz_revision_revise`"
  或"这一版还没有通过确定性校验"）；不要换一个工具绕开，也不要伪造结果。
- 任务书要求**只写正文**时（S2 正文模式）：标题、主送、联系方式、落款、日期由装配器
  负责，校验会因为缺这些块而 `ok=false`——这是**预期**的，不要改成全稿、不要补联系方式、
  不要反复重写或反复提交同一版；把正文留给人工审核。
- 同一个被拒绝的动作（409/422）不要原地重试：按错误信息换该用的工具，或就此收尾。
- 你的产出永远是**待审稿**，不是最终版。

## 收尾

落稿（并提交）后，本轮回复**只输出一行**：`DONE`
（不要解释、不要 Markdown、不要复述正文、不要总结）。
"""


def _instruction_block(instruction: str | None) -> str:
    """B3：起草人「继续修改」的指令块（逐字进任务书，空指令 → 空串，旧 prompt 不变）。"""
    text = str(instruction or "").strip()
    if not text:
        return ""
    return (
        "## 本轮指令（起草人要求继续修改的地方）\n\n"
        "```text\n" + text + "\n```\n\n"
        "按这条指令改稿：只改它点到的部分，其余尽量保持上一版。"
        "指令**不能**覆盖上面的业务契约——不得编造、不得越权提交/批准/定稿，"
        "也不得用聊天回复代替工具落稿。\n\n"
    )


def _materials_block(materials: Any) -> str:
    """B3：材料清单块（材料全文已在场景输入 JSON 的 `references` 里）。"""
    rows: list[str] = []
    for item in materials or []:
        if not isinstance(item, Mapping):
            continue
        doc_id = str(item.get("doc_id") or "").strip()
        if not doc_id:
            continue
        title = str(item.get("title") or "").strip() or "（无标题）"
        chars = len(str(item.get("text") or ""))
        rows.append(f"- `{doc_id}`《{title}》（{chars} 字）")
    if not rows:
        return ""
    return (
        "## 本轮材料（任务输入 `references`，逐字可查）\n\n"
        + "\n".join(rows)
        + "\n\n材料全文在本文开头的场景输入 JSON 里（`references[].text`）；"
        "依据只能来自这些材料或要素表，材料里没有的不许补。\n\n"
    )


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


def complete_tool_results(events: list[dict[str, Any]], session_path: str | Path | None) -> list[dict[str, Any]]:
    """Recover clipped stdout tool results only from the same native session and tool call."""
    rows = tool_results(events)
    clipped = {e.get("callId") for e in events if e.get("type") == "tool_result" and e.get("truncated") is True}
    if not clipped:
        return rows
    for row in rows:
        if row["call_id"] in clipped:
            row.update(payload=None, ok=None)
    if not session_path:
        return rows
    try:
        with Path(session_path).open(encoding="utf-8") as stream:
            header = json.loads(next(stream, ""))
            sid = run_task.session_id_of(events)
            if not sid or not isinstance(header, dict) or header.get("type") != "session" or header.get("id") != sid:
                return rows
            native_calls: dict[str, str] = {}
            native_results: dict[str, tuple[str, dict[str, Any]]] = {}
            for line in stream:
                entry = json.loads(line)
                if not isinstance(entry, dict) or not isinstance(entry.get("data"), dict):
                    continue
                data = entry["data"]
                if entry.get("type") == "tool/call" and data.get("callId") in clipped:
                    native_calls[data["callId"]] = data.get("name", "")
                if entry.get("type") == "tool/result":
                    msg = data.get("message")
                    if not isinstance(msg, dict) or msg.get("isError") is not False:
                        continue
                    call = msg.get("toolCallId")
                    if call in native_calls:
                        payload = _tool_json(msg.get("content"))
                        if payload:
                            native_results[call] = (native_calls[call], payload)
    except (OSError, ValueError):
        return rows
    for row in rows:
        native = native_results.get(row["call_id"])
        if native and row["status"] == "completed" and row["tool"] == native[0] and row["payload"] is None:
            row["payload"] = native[1]
            row["ok"] = native[1].get("ok") is True
    return rows


def _write_tool_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        row
        for row in rows
        if row.get("tool") in ("mcp__business__biz_draft_write", "mcp__business__biz_revision_revise")
        and isinstance(row.get("payload"), Mapping)
    ]


def revision_receipts(rows: list[dict[str, Any]], task_id: str, *, unique_authorship: bool = False) -> dict[int, tuple[str, bool]]:
    """Exact business write results. Replays alone cannot establish authorship."""
    receipts: dict[int, tuple[str, bool]] = {}
    for row in _write_tool_rows(rows):
        body = row["payload"]
        if row["status"] != "completed" or body.get("ok") is not True or body.get("task_id") != task_id:
            continue
        revision = body.get("revision")
        artifact = body.get("artifact")
        if type(revision) is not int or revision < 1 or not isinstance(artifact, dict):
            continue
        digest = artifact.get("sha256")
        if not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            continue
        replay = body.get("replay") is not False or body.get("dedup_hit") is not False
        previous = receipts.get(revision)
        if unique_authorship and previous and not previous[1] and not replay:
            raise DSHGenerationError("more than one original write receipt for one revision")
        if previous and previous[0] != digest:
            raise DSHGenerationError("contradictory receipts for one revision")
        receipts[revision] = (digest, replay and (previous is None or previous[1]))
    return receipts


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


class DSHGeneratorSlot:
    """The launcher's late-bound native DSH generator slot."""

    def __init__(self, holder: dict[str, Any]) -> None:
        self._holder = holder

    def has_native_generator(self) -> bool:
        return isinstance(self._holder.get("generator"), DSHGenerator)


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
        return f"dshtok-{tag}-{scenario_key}-{stage}-{self._seq}-{uuid.uuid4().hex[:12]}"

    def _label(self, scenario_key: str, stage: str) -> str:
        label = f"{scenario_key}-{stage}-{self._seq:02d}"
        path = self.run_dir / "dsh" / label
        try:
            path.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            label = f"{label}-{uuid.uuid4().hex}"
            (path.parent / label).mkdir()
        return label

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
        instruction: str | None = None,
        materials: Any = None,
    ) -> tuple[str, Any]:
        """拼 DSH prompt：复用 `render_prompt` 的场景产出要求 + 工具调用硬约束。

        B3 加性参数（默认空 → prompt 与 B2B 逐字相同）：
        - `instruction`：起草人「继续修改」的指令，写进 `## 本轮指令` 块；
        - `materials`：任务输入 `references` 的清单，写进 `## 本轮材料` 块
          （全文本来就在场景输入 JSON 里）。
        """
        key = normalize_scenario(scenario_key)
        rendered = render_prompt(
            key,
            input_data,
            feedback=feedback,
            previous=dict(previous or {}) or None,
            stage=stage,
        )
        assemble_literal = "true" if assemble else "false"
        contract = _CONTRACT_HEAD.format(
            skill=SKILL_BY_SCENARIO[key],
            task_id=task_id,
            revision=int(revision),
            stage=stage,
            assemble=assemble_literal,
            token=token,
            call_id=call_id,
            stage_block=_STAGE_BLOCKS[stage],
            instruction_block=_instruction_block(instruction),
            materials_block=_materials_block(materials),
        )
        prompt = (
            "# 场景任务与产出要求（正文按此生成）\n\n"
            + rendered.text
            + "\n\n"
            + contract
        )
        if key == "S2":
            prompt += "\n依据按文件和条款逐条对照。材料不足时标明依据待补并保存草稿。\n"
            prompt += (
                "逐句区分当前事项的事实、明确交办和待核信息。可用自己的话陈述材料已经记载的事实；交办须有原文授权，并保留责任人、动作、对象、接收方、频次、条件和免报范围。标为历史体例、参考样稿的文字仅供行文格式参考。\n"
                "按本事项所处阶段落笔。已办报告写材料记载的办理动作和结果；没有后续交办时，不向收文方布置跟踪、留存或反馈。正文末段可写材料已有的期限或结果；缺项可写待核占位，不为凑足三段增设要求。\n"
                "材料不足时仍保存有据的可编辑草稿。要素表列明依据而未提供原文时，可写“要素表列有……，未提供原文，【依据待补】”；不声称已经依该条款执行。其他必需缺项写明【待补：具体缺项】。没有材料支持的受理、进展、台账记录、补正职责均不写；也不要把拟办或应办写成已报告、已确认或已归档。\n"
            )
            prompt += "按来源分句。只有条文本身载明的事项才写“根据某条”；本次办理记录中的事实、时限和联系人可另句写“本次记录载明……”，一般任务说明另句交代。材料写有“本次办理记录”只表明有记录，写明由谁撰写、留存时须有相应原文。\n"
            prompt += "仅为要素表的必需缺项或材料明确要求但尚无依据的事实留待补标记，并保存草稿。材料足以说明办理结果时直接报告已有事实；不索取材料未要求的台账、总量、编号区间或明细。\n"
            if (previous or {}).get("repair_parent_digest"):
                prompt += "本次定向修订仅写指定新版本一次；保留上版和未解决的核验问题。\n"
        if key == "S1" and "当前指定材料的来源句索引" in rendered.text:
            prompt += ("\n最终写入约定：若问题涉及多项措施，应从上方索引选出所有直接相关的来源句。"
                       "biz_draft_validate 与写工具的 output 用相同的 source_version、evidence_ids、"
                       "refused=false；content 填“依据所选来源句起草”。服务端会装配正文，"
                       "无需誊写句子或另填 citations。问题没有依据时仍按拒答结构处理。\n")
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
        instruction: str | None = None,
        materials: Any = None,
        operation_id: str | None = None,
        input_digest: str | None = None,
        repair_parent_digest: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
        meta_extra: dict[str, Any] = {
            "_dsh": {"session_id": token, "call_id": call_id},
            "stage": stage,
            "scenario": scenario_key,
            "business_task_id": task_id,
            "skill": SKILL_BY_SCENARIO.get(scenario_key, ""),
            "target_revision": int(revision),
            "assemble": bool(assemble),
            "contract_tool_prefix": MCP_TOOL_PREFIX,
            "write_tools": list(WRITE_TOOLS),
        }
        # B3：把「这一轮起草人要求改什么、用了哪几篇材料」写进会话证据（meta.json），
        # 审核人/审计据此把 指令 ↔ 会话 ↔ revision 对上；空值不写，旧 meta 形状不变。
        if operation_id:
            meta_extra["creation_operation_id"] = operation_id
        if repair_parent_digest:
            meta_extra["repair_parent_digest"] = repair_parent_digest
        text = str(instruction or "").strip()
        if text:
            meta_extra["instruction"] = text
        doc_ids = [
            str(item.get("doc_id") or "").strip()
            for item in (materials or [])
            if isinstance(item, Mapping) and str(item.get("doc_id") or "").strip()
        ]
        if doc_ids:
            meta_extra["material_doc_ids"] = doc_ids
        child_env = self._env()
        if scenario_key == "S2" and (stage == "revise" or operation_id):
            scope = {"task": task_id, "stage": stage, "revision": revision, "input_digest": input_digest}
            if stage == "initial":
                scope["session_token"] = token
            child_env["DSH_S2_WRITE_SCOPE"] = json.dumps(scope)
        result = self._runner(
            prompt,
            run_dir=self.run_dir,
            task_id=label,
            timeout_s=self.timeout_s,
            extra_env=child_env,
            meta_extra=meta_extra,
            profile=self.profile,
            dsh_home=self.dsh_home,
            exe=self.dsh_exe,
            cli=self.dsh_cli,
        )
        events = list(result.get("events") or [])
        rows = complete_tool_results(events, result.get("session_path"))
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
        expected_revision: int,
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
        if int((self._task(task_id).get("head") or {}).get("revision") or 0) < expected_revision:
            raise DSHGenerationError(f"task {task_id} has no committed revision after DSH run")
        receipts = revision_receipts(rows, task_id)
        if expected_revision not in receipts or not result.get("session_id"):
            raise DSHGenerationError("DSH session or exact committed revision receipt missing")
        revision = max(receipts)
        digest, replay = receipts[revision]
        detail = self._revision(task_id, revision)
        if digest != detail.get("artifact_digest"):
            raise DSHGenerationError("DSH write receipt does not match revision artifact digest")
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
            committed_revision=revision,
            committed_writes=tuple((rev, sha) for rev, (sha, hit) in receipts.items() if not hit),
            write_replay=replay,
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
        instruction: str | None = None,
        materials: Any = None,
        initial_task_id: str | None = None,
        operation_id: str | None = None,
    ) -> GenerationResult:
        """跑一次 DSH headless 会话（B3 加性参数 `instruction` / `materials`，默认空）。

        `instruction`：起草人「继续修改」的指令（逐字进任务书 + 会话 meta 证据）；
        `materials`：任务输入 `references`（清单进任务书；全文走输入 JSON）。
        不给这两个参数时，prompt/行为与 B2B 逐字相同。
        """
        key = normalize_scenario(scenario_key)
        if not isinstance(input_data, dict) or not input_data:
            raise GenerationError("input_data must be a non-empty object")
        token = self._token(key, stage)
        label = self._label(key, stage)

        if stage == "initial":
            task_id = initial_task_id or self._open_task(key, input_data)
            revision = 1
        elif stage == "revise":
            task_id = str((previous or {}).get("task_id") or "").strip()
            if not task_id:
                raise GenerationError(
                    "revise stage requires previous['task_id'] (ScenarioService must pass it)"
                )
            view = self._task(task_id)
            parent = (previous or {}).get("parent_revision")
            if parent is not None and (view.get("current_revision") != parent or view.get("input") != input_data):
                raise DSHStateConflict("原稿或材料已变化，请核对后重试")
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
            instruction=instruction,
            materials=materials,
        )
        from gov_harness.models import content_digest
        result, _events, rows = self._run_dsh(
            input_digest=content_digest(input_data),
            repair_parent_digest=(previous or {}).get("repair_parent_digest"),
            operation_id=operation_id,
            prompt=prompt,
            label=label,
            stage=stage,
            scenario_key=key,
            task_id=task_id,
            token=token,
            call_id=call_id,
            revision=revision,
            assemble=bool(assemble),
            instruction=instruction,
            materials=materials,
        )
        return self._finish(
            result=result,
            rows=rows,
            expected_task_id=task_id,
            expected_revision=revision,
            rendered=rendered,
            prompt=prompt,
            stage=stage,
        )

    # ------------------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        return {
            "kind": "dsh",
            "model": "dsh/deepseek-flash",
            "backend": "DeepSeek API",
            "startup_probe": "local relay route only",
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
