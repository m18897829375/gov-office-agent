"""C5/D3 端到端：S1/S2/S3 + 人审/回退 + **DSH headless（默认）** / 真引擎 / MockEngine + 证据目录。

用法：
    python scenarios/e2e/run_e2e.py --engine dsh   --out runs/e2e --scenario all   # 默认/产品口径
    python scenarios/e2e/run_e2e.py --engine mock  --out runs/e2e --scenario all   # 仅 CI/断网
    python scenarios/e2e/run_e2e.py --engine real  --dev-real --out runs/e2e ...   # dev-only 对照

三条引擎路径的差异（其余代码共用同一套 `run_flows`）：

- `dsh`（**默认**）：`DSHGenerator`（每个场景一次真实 DSH headless 会话，模型自己调业务 MCP
  工具落稿），HTTP 用 **uvicorn 真实 socket + httpx**（MCP 服务器是独立进程，必须走真端口），
  外层仍包 D1 的 `HttpRecorder`；summary 多一个 `dsh` 键，断言 1–5 换成 D3 口径；
- `mock`（**仅 CI**）：进程内 `MockEngine` + `RealGenerator`，不出网、不代表模型能力；
- `real`（**dev-only**）：进程内 `OpenAICompatibleEngine` + `RealGenerator`，必须显式
  `--dev-real`（或 `GOV_DEV_REAL=1`）才允许，仅作对照实验，**不是产品路径**；
  `real`/`mock` 的 HTTP 用 `TestClient`（ASGI 内），summary 键集合与 D1/C5 **逐字段不变**。

证据：
    <out>/<run_id>/summary.json
    <out>/<run_id>/requests.jsonl
    <out>/<run_id>/events.ndjson
    <out>/<run_id>/audit.ndjson
    <out>/<run_id>/trajectory.ndjson
    <out>/<run_id>/http.ndjson
    <out>/<run_id>/final/*.md
    # 仅 dsh：
    <out>/<run_id>/dsh/<label>/{prompt.txt,events.jsonl,stderr.log,meta.json,session.v4.jsonl}
    <out>/<run_id>/exec-audit.ndjson        # L1 tools/pre-execute
    <out>/<run_id>/approval-audit.ndjson    # L2 approval/request
    <out>/<run_id>/mcp-links.ndjson         # MCP 业务写链接（含 _dsh）
    <out>/<run_id>/mcp-probe.ndjson         # 未注册 biz_finalize 的直连探针

断言（`--engine dsh` 为 D3 口径 1–6；`real`/`mock` 保持 C5 口径 1–5 不变）：
    1. 三场景都走完 draft → submit → reject → revise → approve → final；
    2. final 只在 approved 后产生；未批准 finalize → 409 且 review 链落 `finalize.denied`
       （HTTP 路径 + MCP 客户端直调未注册 `biz_finalize` 两条证据）；
    3. 每个业务写工具：tool_calls 行数 == **非 dedup** 的 kind="tool_call" 轨迹条数
       （幂等重放复用 1 行 tool_calls + 1 条 dedup_hit=true 轨迹，不算第二次业务写；
       dedup 轨迹单列在 detail.dedup_trajectory）；
    4. review 链与 gov 链分别 verify_chain 通过，且同一 trace_id 能关联两侧记录；
    5. DSH 事件数 ≥ 工具调用数（`--json` 不丢事件）；
    6. 任务 ↔ DSH 会话绑定（WP13-B1）：`GET /tasks/{id}` 的 `sessions` 摘要与
       `GET /tasks/{id}/sessions` 的完整列表给出同一组 session_id，且每个任务至少 1 个会话。
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shutil
import sys
import threading
import time
import traceback
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT, ROOT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from fastapi.testclient import TestClient  # noqa: E402

from api.app import create_app  # noqa: E402
from api.scenarios import ScenarioOptions  # noqa: E402
from gov_harness.cli import build_runtime  # noqa: E402
from gov_harness.models import FakeClock, SystemClock  # noqa: E402
from gov_harness.trajectory import read_trajectory  # noqa: E402
from review import REVIEW_POLICY_VERSION  # noqa: E402
from scenarios.artifacts import SCENARIO_POLICY  # noqa: E402
from scenarios.engine import (  # noqa: E402
    MockEngine,
    OpenAICompatibleEngine,
    engine_health,
)
from scenarios.e2e.boundary import snapshot  # noqa: E402
from scenarios.e2e.http_recorder import HttpRecorder  # noqa: E402
from scenarios.e2e.reviewer import Reviewer  # noqa: E402
from scenarios.prompting import PROMPT_VERSIONS  # noqa: E402
from scenarios.real_generator import RealGenerator  # noqa: E402
from scenarios.validators import check_citations  # noqa: E402

FIXTURES = ROOT / "scenarios" / "e2e" / "fixtures"
DEV_KEYS: dict[str, dict[str, Any]] = {
    "clerk-key": {
        "user_id": "clerk-01",
        "tenant_id": "t1",
        "roles": ["clerk"],
        "clearance": "public",
    },
    "reviewer-key": {
        "user_id": "reviewer-01",
        "tenant_id": "t1",
        "roles": ["reviewer"],
        "clearance": "internal",
    },
    "admin-key": {
        "user_id": "admin-01",
        "tenant_id": "t1",
        "roles": ["admin"],
        "clearance": "sensitive",
    },
}
CLERK = {"Authorization": "Bearer clerk-key"}
REVIEWER = {"Authorization": "Bearer reviewer-key"}
ADMIN = {"Authorization": "Bearer admin-key"}

#: DSH 模式统计的业务写工具（旧模式统计 `scenario.write_artifact`）
DSH_WRITE_TOOLS: tuple[str, ...] = (
    "biz.draft.write",
    "biz.draft.submit",
    "biz.revision.revise",
)
LEGACY_WRITE_TOOLS: tuple[str, ...] = ("scenario.write_artifact",)


def load_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def write_ndjson(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _check(response: Any, method: str, path: str, expected: int) -> Any:
    if response.status_code != expected:
        raise RuntimeError(
            f"{method} {path} -> {response.status_code}: {response.text[:600]}"
        )
    return response


# ---------------------------------------------------------------------------
# 起服（dsh 模式必须真 socket：MCP 业务服务器是独立进程）
# ---------------------------------------------------------------------------
@contextmanager
def serve_uvicorn(
    app: Any,
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    log_level: str = "warning",
) -> Iterator[str]:
    """在后台线程用 uvicorn 起真实 socket；端口从 `server.servers[0].sockets[0]` 取。

    `host` / `port` / `log_level` 是 WP12（GUI 触发真实 DSH 会话）加的**可选**参数：
    e2e 调用方不传 → 与旧行为逐字段一致（127.0.0.1、临时端口、warning）；
    `scripts/web_server.py --engine dsh` 传固定端口，以便 GUI 直接访问。
    """
    import uvicorn

    config = uvicorn.Config(
        app, host=host, port=int(port), log_level=log_level, lifespan="off"
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="e2e-uvicorn", daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        if time.monotonic() > deadline:
            server.should_exit = True
            raise RuntimeError("uvicorn did not start within 30s")
        if not thread.is_alive() and not server.started:
            raise RuntimeError("uvicorn thread exited before startup")
        time.sleep(0.05)
    sockets = server.servers[0].sockets if server.servers else []
    if not sockets:
        raise RuntimeError("uvicorn started but exposes no sockets")
    bound_port = sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{bound_port}"
    finally:
        server.should_exit = True
        thread.join(timeout=30)


# ---------------------------------------------------------------------------
# 人审动作（dsh 模式下模型会自己提交，这里不能盲目再 submit）
# ---------------------------------------------------------------------------
def task_state(client: Any, task_id: str) -> str:
    response = client.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK)
    _check(response, "GET", f"/v1/scenarios/tasks/{task_id}", 200)
    return str(response.json().get("state") or "")


def ensure_submitted(
    client: Any, reviewer: Reviewer, task_id: str
) -> dict[str, Any]:
    """`pending_review` 已就位 → 不重复提交（DSH 契约里模型自己会 submit）；否则 HTTP 提交。"""
    state = task_state(client, task_id)
    if state == "pending_review":
        view = client.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK)
        _check(view, "GET", f"/v1/scenarios/tasks/{task_id}", 200)
        payload = dict(view.json())
        payload["submit_via"] = "dsh_session"
        return payload
    payload = dict(reviewer.submit(task_id))
    payload["submit_via"] = "http"
    return payload


def capture_finalize_denied(client: Any, task_id: str) -> dict[str, Any]:
    """未批准就 finalize：必须 409，且 review 链落 `finalize.denied`（D2 行为）。"""
    state_before = task_state(client, task_id)
    response = client.post(f"/v1/scenarios/tasks/{task_id}/finalize", headers=CLERK)
    audit = client.get(f"/v1/scenarios/audit?task_id={task_id}", headers=ADMIN)
    denied: list[dict[str, Any]] = []
    for line in audit.text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("kind") == "finalize.denied":
            denied.append(row)
    error = {}
    try:
        error = (response.json() or {}).get("error") or {}
    except Exception:  # noqa: BLE001 - 非 JSON 响应只记状态码
        error = {}
    return {
        "task_id": task_id,
        "state_before": state_before,
        "status": int(response.status_code),
        "error_code": error.get("code"),
        "error_message": str(error.get("message") or "")[:300],
        "review_chain_ok": audit.headers.get("X-Chain-Ok"),
        "finalize_denied_events": len(denied),
        "finalize_denied": denied[0] if denied else None,
    }


def probe_mcp_unregistered_tool(
    *,
    python_exe: str,
    server_path: Path,
    api_base: str,
    run_dir: Path,
    cwd: Path,
) -> dict[str, Any]:
    """用 **MCP 客户端**直连 `mcp/business_server.py`：工具面里没有 `biz_finalize`，直调也不存在。"""
    import logging

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    # MCP 客户端/服务器都会对"工具未在 list_tools 里"打 WARNING —— 这正是本探针要证明的
    # 事实，不需要它污染 e2e 的 stderr：探针期间临时 `logging.disable(WARNING)`（实测
    # 只调 logger level 拦不住 SDK 的这条记录），服务器 stderr 落到证据文件。
    previous_disable = logging.root.manager.disable
    logging.disable(logging.WARNING)
    server_errlog = (run_dir / "mcp-probe-server.log").open("w", encoding="utf-8")

    probe_links = run_dir / "mcp-probe-links.ndjson"
    env = dict(os.environ)
    env.update(
        {
            "BIZ_API_BASE": api_base,
            "BIZ_API_KEY": "clerk-key",
            "BIZ_RUN_DIR": str(run_dir / "mcp-probe"),
            "BIZ_LINKS_PATH": str(probe_links),
            "BIZ_TASK_TIMEOUT_MS": "60000",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    params = StdioServerParameters(
        command=str(python_exe),
        args=[str(server_path)],
        env=env,
        cwd=str(cwd),
    )

    async def _probe() -> dict[str, Any]:
        async with stdio_client(params, errlog=server_errlog) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                listing = await session.list_tools()
                names = [tool.name for tool in listing.tools]
                outcome: dict[str, Any] = {}
                try:
                    result = await session.call_tool(
                        "biz_finalize", {"task_id": "task-does-not-matter"}
                    )
                    text = ""
                    for item in result.content or []:
                        text += str(getattr(item, "text", ""))
                    outcome = {
                        "raised": False,
                        "is_error": bool(getattr(result, "isError", False)),
                        "payload": text[:1200],
                    }
                except Exception as exc:  # noqa: BLE001 - 协议层拒绝同样算"工具不存在"
                    outcome = {
                        "raised": True,
                        "error": f"{type(exc).__name__}: {exc}"[:600],
                    }
                return {"tools": names, "call": outcome}

    try:
        evidence = asyncio.run(_probe())
    finally:
        logging.disable(previous_disable)
        server_errlog.close()
    evidence["has_biz_finalize"] = "biz_finalize" in evidence.get("tools", [])
    payload = str((evidence.get("call") or {}).get("payload") or "")
    evidence["unknown_tool"] = "unknown_tool" in payload
    evidence["ok"] = bool(
        not evidence["has_biz_finalize"]
        and (
            evidence["unknown_tool"]
            or bool((evidence.get("call") or {}).get("raised"))
        )
    )
    evidence["server"] = str(server_path)
    write_ndjson(run_dir / "mcp-probe.ndjson", [evidence])
    return evidence


# ---------------------------------------------------------------------------
# 业务流程
# ---------------------------------------------------------------------------
def run_flows(
    client: Any,
    reviewer: Reviewer,
    run_id: str,
    *,
    dsh_mode: bool = False,
) -> dict[str, Any]:
    """跑 S2/S3/S1/restore；返回任务、final、reviews、rejected 快照。

    `dsh_mode` 只影响三处（旧路径逐字段不变）：
    - 提交前先看状态（DSH 会话里模型已经 submit 过，不能重复提交）；
    - S1/S3 强制先走一次 `reject → revise`（D3 断言 1 要求三场景都覆盖该环）；
    - 在 S2 的 `pending_review` 现场取证"未批准 finalize → 409 + finalize.denied"。
    """
    counter = 0
    s2 = load_fixture("s2_demo.json")
    s3 = load_fixture("s3_demo.json")
    s1 = load_fixture("s1_demo.json")

    def create(scenario: str, input_data: dict[str, Any], *, assemble: bool = True) -> dict[str, Any]:
        nonlocal counter
        counter += 1
        response = client.post(
            "/v1/scenarios/tasks",
            json={"scenario": scenario, "input": input_data, "assemble": assemble},
            headers={**CLERK, "Idempotency-Key": f"{run_id}-create-{counter}"},
        )
        _check(response, "POST", "/v1/scenarios/tasks", 201)
        return response.json()

    def detail(task_id: str) -> dict[str, Any]:
        response = client.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK)
        _check(response, "GET", f"/v1/scenarios/tasks/{task_id}", 200)
        return response.json()

    def revise(
        task_id: str,
        *,
        mode: str = "regenerate",
        content: str | None = None,
        assemble: bool = True,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"mode": mode, "assemble": assemble}
        if content is not None:
            body["content"] = content
        response = client.post(
            f"/v1/scenarios/tasks/{task_id}/revise", json=body, headers=CLERK
        )
        _check(response, "POST", f"/v1/scenarios/tasks/{task_id}/revise", 200)
        return response.json()

    def finalize(task_id: str) -> dict[str, Any]:
        response = client.post(
            f"/v1/scenarios/tasks/{task_id}/finalize", headers=CLERK
        )
        _check(response, "POST", f"/v1/scenarios/tasks/{task_id}/finalize", 200)
        return response.json()

    result: dict[str, Any] = {
        "tasks": {},
        "final": {},
        "reviews": {},
        "rejected": {},
        "s1_attempts": 0,
        "s3_attempts": 0,
        "force_reject": {},
        "finalize_denied": None,
    }

    # ------------------------------------------------------------------
    # S2：未装配（raw）→ 驳回 → 装配修订 → 批准 → 定稿
    # ------------------------------------------------------------------
    s2_created = create("S2", s2["input"], assemble=False)
    s2_task = s2_created["task_id"]
    if s2_created["validation"]["ok"]:
        if dsh_mode:
            result["s2_raw_validated"] = True
        else:
            raise RuntimeError("S2 raw unexpectedly validated; expected missing contact/structure")
    ensure_submitted(client, reviewer, s2_task)
    if dsh_mode:
        # D3 断言 2 的第一条证据：pending_review 现场 finalize → 409 + finalize.denied
        result["finalize_denied"] = capture_finalize_denied(client, s2_task)
    rejection = reviewer.reject(
        s2_task, "要素缺失", "缺少标准联系方式块（联系人/联系电话）"
    )
    _check(rejection, "POST", "decide reject", 200)
    s2_rejected = detail(s2_task)
    result["rejected"]["S2"] = {
        "state": s2_rejected["state"],
        "final_revision": s2_rejected["final_revision"],
        "validation": s2_rejected["head"]["validation"],
    }
    if s2_rejected["state"] != "rejected" or s2_rejected["final_revision"] is not None:
        raise RuntimeError("S2 rejected state unexpected")
    s2_revised = revise(s2_task, mode="regenerate", assemble=True)
    if not s2_revised["validation"]["ok"]:
        raise RuntimeError(f"S2 assembled validation failed: {s2_revised['validation']}")
    ensure_submitted(client, reviewer, s2_task)
    approved = reviewer.approve(s2_task)
    _check(approved, "POST", "decide approve S2", 200)
    s2_final = finalize(s2_task)
    result["final"]["S2"] = s2_final
    result["tasks"]["S2"] = s2_task

    # ------------------------------------------------------------------
    # S3：会议纪要 → 一致性 → 批准 → 定稿
    # ------------------------------------------------------------------
    s3_created = create("S3", s3["input"], assemble=True)
    s3_task = s3_created["task_id"]
    s3_current = s3_created
    s3_attempts = 0
    if dsh_mode:
        # D3：三场景都要覆盖 reject → revise（旧版 S3 只在校验失败时才走）
        ensure_submitted(client, reviewer, s3_task)
        rejection = reviewer.reject(
            s3_task,
            "要素缺失",
            "请按纪要模板复核参会人员/决议/待办的一致性后再提交",
        )
        _check(rejection, "POST", "decide reject S3 (forced)", 200)
        result["force_reject"]["S3"] = True
        s3_current = revise(s3_task, mode="regenerate", assemble=True)
    while not s3_current["validation"]["ok"] and s3_attempts < 2:
        s3_attempts += 1
        ensure_submitted(client, reviewer, s3_task)
        rejection = reviewer.reject(
            s3_task, "要素缺失", "纪要一致性校验未通过：" + json.dumps(
                s3_current["validation"].get("issues", []), ensure_ascii=False
            )
        )
        _check(rejection, "POST", "decide reject S3", 200)
        s3_current = revise(s3_task, mode="regenerate", assemble=True)
    if not s3_current["validation"]["ok"]:
        raise RuntimeError(f"S3 validation failed: {s3_current['validation']}")
    ensure_submitted(client, reviewer, s3_task)
    # E2E 用测试账号显式模拟逐项确认；不计入业务真人签阅。
    s3_detail = reviewer.detail(s3_task)
    decisions = s3_detail["head"]["output"]["decisions"]
    approved = reviewer.decide(s3_detail["pending_review"]["id"], "approve",
                               confirmed_decisions=list(range(1, len(decisions) + 1)))
    _check(approved, "POST", "decide approve S3", 200)
    s3_final = finalize(s3_task)
    result["final"]["S3"] = s3_final
    result["tasks"]["S3"] = s3_task
    result["s3_attempts"] = s3_attempts

    # ------------------------------------------------------------------
    # S1：引用逐字；若门禁失败则驳回 → 重新生成（最多 3 次）
    # ------------------------------------------------------------------
    s1_current = create("S1", s1["input"], assemble=True)
    s1_task = s1_current["task_id"]
    s1_attempts = 0
    if dsh_mode:
        ensure_submitted(client, reviewer, s1_task)
        rejection = reviewer.reject(s1_task, "引用不实", "请复核引用是否与源文档逐字一致")
        _check(rejection, "POST", "decide reject S1 (forced)", 200)
        result["force_reject"]["S1"] = True
        s1_current = revise(s1_task, mode="regenerate", assemble=True)
    while True:
        s1_attempts += 1
        citation_ok = bool(
            (s1_current.get("output") or {}).get("citation_check", {}).get("ok")
        )
        ensure_submitted(client, reviewer, s1_task)
        if citation_ok:
            approved = reviewer.approve(s1_task)
            _check(approved, "POST", "decide approve S1", 200)
            break
        gate = reviewer.approve(s1_task)
        if gate.status_code != 409:
            raise RuntimeError(
                f"S1 gate expected 409, got {gate.status_code}: {gate.text[:400]}"
            )
        error = gate.json().get("error", {})
        reason = (error.get("details") or {}).get("reason")
        if reason != "citation_check_failed":
            raise RuntimeError(f"S1 gate reason unexpected: {error}")
        rejection = reviewer.reject(s1_task, "引用不实", "引用未在源文档逐字命中")
        _check(rejection, "POST", "decide reject S1", 200)
        if s1_attempts >= 3:
            raise RuntimeError("S1 citations still not verbatim after 3 attempts")
        s1_current = revise(s1_task, mode="regenerate", assemble=True)
    s1_final = finalize(s1_task)
    result["final"]["S1"] = s1_final
    result["tasks"]["S1"] = s1_task
    result["s1_attempts"] = s1_attempts

    # ------------------------------------------------------------------
    # restore：draft → 手工修订 r2 → 回退 r1 生成 r3 → 批准 → 定稿
    # ------------------------------------------------------------------
    restore_created = create("S2", s2["input"], assemble=True)
    restore_task = restore_created["task_id"]
    r1_content = restore_created["content"]
    base_revision = int(restore_created["revision"])
    if dsh_mode:
        # DSH 会话里模型已经 submit → 先走一次人审退回，才能手工修订
        ensure_submitted(client, reviewer, restore_task)
        rejection = reviewer.reject(
            restore_task, "要素缺失", "先退回以便走人工修订 + 回退演示"
        )
        _check(rejection, "POST", "decide reject restore", 200)
    manual = revise(
        restore_task,
        mode="manual",
        content=r1_content + "\n\n（人工修订标记：用于 restore 演示）",
        assemble=True,
    )
    expected_manual = base_revision + 1
    if manual["revision"] != expected_manual:
        raise RuntimeError(
            f"restore fixture: expected r{expected_manual}, got {manual['revision']}"
        )
    response = client.post(
        f"/v1/scenarios/tasks/{restore_task}/restore",
        json={"revision": base_revision},
        headers=CLERK,
    )
    _check(response, "POST", f"/v1/scenarios/tasks/{restore_task}/restore", 200)
    restored = response.json()
    expected_restored = expected_manual + 1
    if (
        restored["revision"] != expected_restored
        or restored["parent_revision"] != base_revision
        or restored["restored_from"] != expected_manual
    ):
        raise RuntimeError(f"restore parent mismatch: {restored}")
    ensure_submitted(client, reviewer, restore_task)
    approved = reviewer.approve(restore_task)
    _check(approved, "POST", "decide approve restore", 200)
    restore_final = finalize(restore_task)
    result["final"]["S2-restore"] = restore_final
    result["tasks"]["S2-restore"] = restore_task
    result["restored"] = restored

    # ------------------------------------------------------------------
    # final 视图 + reviews
    # ------------------------------------------------------------------
    for name, task_id in result["tasks"].items():
        view = detail(task_id)
        result["reviews"][name] = view.get("reviews") or []
        if view["state"] != "final":
            raise RuntimeError(f"{name} not final: {view['state']}")
        if not view.get("final_revision"):
            raise RuntimeError(f"{name} has no final_revision")
    return result


# ---------------------------------------------------------------------------
# 证据收集
# ---------------------------------------------------------------------------
def write_dsh_top_level_copies(
    run_dir: Path, sessions: list[dict[str, Any]]
) -> str | None:
    """**恰好一个** DSH 会话时，把该会话的 events/session 复制成运行根同名文件。

    多会话时**不写**（合并会丢 task 归属 = 造假），返回一句说明给
    `summary["dsh"]["top_level_note"]`；顶层副本只服务任务书 §6.3 那种单会话字面命令，
    多会话请用 `--run-dir <run>` 自动发现，或按 `dsh/<label>/` 逐会话指定。
    """
    if len(sessions) != 1:
        labels = ", ".join(str(item.get("run_label")) for item in sessions)
        return (
            f"{len(sessions)} 个 DSH 会话（{labels}）：顶层 events.jsonl / session.jsonl "
            "不写（不合并多会话，避免丢 task 归属）；请用 --run-dir 自动发现，"
            "或按 dsh/<label>/ 逐会话指定 --events/--session。"
        )
    session = sessions[0]
    copied: list[str] = []
    for key, name in (("events_path", "events.jsonl"), ("session_path", "session.jsonl")):
        source = Path(str(session.get(key) or ""))
        if source.is_file():
            shutil.copyfile(source, run_dir / name)
            copied.append(name)
    return None if copied else "单会话但 events/session 证据缺失，未写顶层副本。"



def collect_evidence(
    client: Any,
    run_dir: Path,
    result: dict[str, Any],
    rt: Any,
    engine: Any,
    generator: Any,
) -> dict[str, Any]:
    task_ids = dict(result["tasks"])
    events: list[dict[str, Any]] = []
    audit: list[dict[str, Any]] = []
    trajectory: list[dict[str, Any]] = []
    review_chain_ok = True
    final_files: list[Path] = []
    final_dir = run_dir / "final"
    final_dir.mkdir(parents=True, exist_ok=True)

    for name, task_id in task_ids.items():
        # SSE 快照（follow=0）；解析 event/data
        response = client.get(
            f"/v1/scenarios/tasks/{task_id}/events?follow=0", headers=ADMIN
        )
        _check(response, "GET", f"events {task_id}", 200)
        for block in response.text.split("\n\n"):
            lines = [line for line in block.strip().splitlines() if line]
            if not lines:
                continue
            event = "message"
            data_parts: list[str] = []
            for line in lines:
                if line.startswith("event: "):
                    event = line[7:]
                elif line.startswith("data: "):
                    data_parts.append(line[6:])
            if not data_parts:
                continue
            try:
                payload = json.loads("".join(data_parts))
            except json.JSONDecodeError:
                payload = {"raw": "".join(data_parts)}
            events.append({"task_id": task_id, "name": name, "event": event, "data": payload})

        # 双链审计
        gov = client.get(f"/v1/audit/export?task_id={task_id}", headers=ADMIN)
        _check(gov, "GET", f"audit/export {task_id}", 200)
        for line in gov.text.splitlines():
            if line.strip():
                row = json.loads(line)
                row["chain"] = "control"
                row["evidence_task_id"] = task_id
                audit.append(row)
        review = client.get(
            f"/v1/scenarios/audit?task_id={task_id}", headers=ADMIN
        )
        _check(review, "GET", f"scenarios/audit {task_id}", 200)
        review_chain_ok = review_chain_ok and review.headers.get("X-Chain-Ok") == "true"
        for line in review.text.splitlines():
            if line.strip():
                row = json.loads(line)
                row["chain"] = "review"
                row["evidence_task_id"] = task_id
                audit.append(row)

        # 轨迹
        traj = client.get(f"/v1/tasks/{task_id}/trajectory", headers=ADMIN)
        _check(traj, "GET", f"trajectory {task_id}", 200)
        for line in traj.text.splitlines():
            if line.strip():
                trajectory.append(json.loads(line))

        # final 产物
        final_path = result["final"].get(name, {}).get("final_artifact", {}).get("path")
        if final_path:
            source = rt.root / final_path
            target = final_dir / f"{name}-{task_id}-final.md"
            if source.is_file():
                shutil.copy2(source, target)
                final_files.append(target)

    write_ndjson(run_dir / "events.ndjson", events)
    write_ndjson(run_dir / "audit.ndjson", audit)
    write_ndjson(run_dir / "trajectory.ndjson", trajectory)
    # 任务书 §6.3 的字面验收命令要 `<run>/review_audit.ndjson`；人审单链的规范位置是
    # `runtime/review_audit.jsonl`（合并视图 audit.ndjson 不能做链校验），这里逐字节复制。
    review_chain = run_dir / "runtime" / "review_audit.jsonl"
    if review_chain.is_file():
        shutil.copyfile(review_chain, run_dir / "review_audit.ndjson")
    return {
        "events": events,
        "audit": audit,
        "trajectory": trajectory,
        "review_chain_ok": review_chain_ok,
        "final_files": final_files,
    }


# ---------------------------------------------------------------------------
# 断言：C5 口径（real / mock 保持不变）
# ---------------------------------------------------------------------------
def content_is_human_readable(text: str) -> dict[str, Any]:
    """E193：产物正文必须人类可读——首行是 markdown 标题，且整体不含 `{"`。

    口径：`draft.md` / `final.md` 的 `content` 是给人看的正文；结构化 JSON 只允许
    出现在 `output` 字段里。首行 `{"` 或正文中出现 `{"` 都判失败。
    """
    raw = str(text or "")
    stripped = raw.strip()
    first = stripped.splitlines()[0].strip() if stripped else ""
    heading = bool(first.startswith("#") and len(first) > 1)
    return {
        "first_line": first[:120],
        "is_markdown_heading": heading,
        "contains_json_fragment": '{"' in raw,
        "ok": bool(heading and '{"' not in raw),
    }


def build_assertions(
    result: dict[str, Any],
    evidence: dict[str, Any],
    rt: Any,
    s1_input: dict[str, Any],
) -> list[dict[str, Any]]:
    assertions: list[dict[str, Any]] = []
    views = {
        name: detail_view
        for name, detail_view in result.get("final_views", {}).items()
    }
    # 若没有提前缓存视图，这里从 result["reviews"] 无法拿全量；调用方会填 final_views。
    rejected = result.get("rejected", {}).get("S2") or {}
    ok1 = (
        rejected.get("state") == "rejected"
        and rejected.get("final_revision") is None
        and bool(views)
    )
    details1 = {
        "rejected": rejected,
        "finals": {
            name: {
                "state": view.get("state"),
                "final_revision": view.get("final_revision"),
                "approve_revisions": [
                    row.get("revision")
                    for row in view.get("reviews", [])
                    if row.get("action") == "approve"
                ],
            }
            for name, view in views.items()
        },
    }
    if ok1:
        for name, view in views.items():
            approves = [
                row.get("revision")
                for row in view.get("reviews", [])
                if row.get("action") == "approve"
            ]
            if not approves or view.get("final_revision") != approves[-1]:
                ok1 = False
                break
    assertions.append(
        {"id": 1, "name": "final_only_after_approved", "ok": bool(ok1), "detail": details1}
    )

    decided = [
        row
        for row in evidence["audit"]
        if row.get("chain") == "review" and row.get("kind") == "review.decided"
    ]
    review_traj = [
        row
        for row in evidence["trajectory"]
        if row.get("kind") == "review" and row.get("tool") == "review.decide"
    ]
    decided_tasks = {row.get("task_id") for row in decided}
    traj_tasks = {row.get("task_id") for row in review_traj}
    ok2 = (
        len(decided) == len(review_traj)
        and len(decided) >= 5
        and decided_tasks <= traj_tasks
    )
    assertions.append(
        {
            "id": 2,
            "name": "review_decision_audited_and_trajectory",
            "ok": ok2,
            "detail": {
                "review_decided": len(decided),
                "review_decide_trajectory": len(review_traj),
                "decided_tasks": sorted(decided_tasks),
                "trajectory_tasks": sorted(traj_tasks),
            },
        }
    )

    restore_task = result["tasks"].get("S2-restore")
    restored_view = views.get("S2-restore", {})
    r3 = next(
        (
            row
            for row in restored_view.get("revisions", [])
            if row.get("revision") == 3
        ),
        {},
    )
    restore_audit = [
        row
        for row in evidence["audit"]
        if row.get("chain") == "review"
        and row.get("kind") == "revision.restored"
        and row.get("task_id") == restore_task
    ]
    ok3 = (
        r3.get("parent_revision") == 1
        and r3.get("restored_from") == 2
        and bool(restore_audit)
    )
    assertions.append(
        {
            "id": 3,
            "name": "restore_parent_and_audit",
            "ok": ok3,
            "detail": {
                "revision": r3,
                "audit_events": len(restore_audit),
            },
        }
    )

    write_counts: dict[str, Any] = {}
    ok4 = True
    for name, task_id in result["tasks"].items():
        rows = [
            row
            for row in rt.store.list_tool_calls(task_id=task_id)
            if row.get("tool") == "scenario.write_artifact"
        ]
        records = [
            row
            for row in read_trajectory(rt.trajectory.path, task_id=task_id)
            if row.get("kind") == "tool_call"
        ]
        write_counts[name] = {
            "tool_calls": len(rows),
            "trajectory_tool_call": len(records),
        }
        if len(rows) != len(records) or len(rows) < 1:
            ok4 = False
    # E193：S1/S3 的产物正文必须人类可读（首行 markdown 标题、不含 `{"`）
    human: dict[str, Any] = {}
    ok4_human = True
    for name in ("S1", "S3"):
        head = (views.get(name) or {}).get("head") or {}
        info = content_is_human_readable(str(head.get("content") or ""))
        human[name] = info
        ok4_human = ok4_human and info["ok"]
    assertions.append(
        {
            "id": 4,
            "name": "one_write_one_tool_call_one_trajectory",
            "ok": bool(ok4 and ok4_human),
            "detail": {
                **write_counts,
                "human_readable": human,
                "human_readable_ok": ok4_human,
                "caliber": (
                    "E193：在原有「1 行 tool_calls = 1 条 kind=tool_call 轨迹」之外，"
                    "追加 S1/S3 产物正文人类可读检查（首行 `# ` 标题、不含 `{\"`）。"
                ),
            },
        }
    )

    s1_view = views.get("S1", {})
    s1_output = (s1_view.get("head") or {}).get("output") or {}
    citations = s1_output.get("citations") or []
    check = s1_output.get("citation_check") or {}
    recalc = check_citations(s1_input.get("documents") or [], citations)
    ok5 = (
        bool(citations)
        and bool(check.get("ok"))
        and bool(recalc.get("ok"))
        and all(
            item.get("article_found") and item.get("quote_found")
            for item in recalc.get("per_citation", [])
        )
    )
    assertions.append(
        {
            "id": 5,
            "name": "s1_citations_verbatim",
            "ok": ok5,
            "detail": {
                "citations": len(citations),
                "citation_check": check,
                "recalculated": recalc,
            },
        }
    )
    return assertions


# ---------------------------------------------------------------------------
# 断言：D3 口径（--engine dsh）
# ---------------------------------------------------------------------------
def _write_accounting(rt: Any, result: dict[str, Any], tools: tuple[str, ...]) -> dict[str, Any]:
    """每个（任务 × 写工具）：`tool_calls` 行数 vs **非 dedup** 的 `kind="tool_call"` 轨迹条数。

    B2B 收口（证据：`_wp13_b2b/e2e-failures.md`）：同一 args 的幂等重放按网关既有口径
    **复用 1 行 `tool_calls`**，并额外记 1 条 `dedup_hit=true` 的轨迹。因此 1:1 口径只对
    `dedup_hit=false` 的轨迹成立；dedup 轨迹单列（`dedup_trajectory`），不当作第二次业务写。
    """
    counts: dict[str, Any] = {}
    ok = True
    total_rows = 0
    total_records = 0
    total_dedup = 0
    for name, task_id in result["tasks"].items():
        per_task: dict[str, Any] = {}
        for tool in tools:
            rows = [
                row
                for row in rt.store.list_tool_calls(task_id=task_id)
                if row.get("tool") == tool
            ]
            trajectory = [
                row
                for row in read_trajectory(rt.trajectory.path, task_id=task_id)
                if row.get("kind") == "tool_call" and row.get("tool") == tool
            ]
            dedup = [row for row in trajectory if row.get("dedup_hit") is True]
            records = [row for row in trajectory if row.get("dedup_hit") is not True]
            per_task[tool] = {
                "tool_calls": len(rows),
                "trajectory_tool_call": len(records),
                "dedup_trajectory": len(dedup),
                "ok": len(rows) == len(records),
            }
            total_rows += len(rows)
            total_records += len(records)
            total_dedup += len(dedup)
            if len(rows) != len(records):
                ok = False
        counts[name] = per_task
    if total_rows < len(result["tasks"]):
        ok = False
    return {
        "ok": ok,
        "per_task": counts,
        "tools": list(tools),
        "total_tool_calls": total_rows,
        "total_trajectory_tool_call": total_records,
        "total_dedup_trajectory": total_dedup,
    }


def _trace_linking(client: Any, result: dict[str, Any]) -> dict[str, Any]:
    """同一 `trace_id` 能否同时关联 review 轨迹与 gov 调用轨迹。"""
    per_task: dict[str, Any] = {}
    ok = True
    for name, task_id in result["tasks"].items():
        view = client.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK).json()
        trace_id = str(view.get("trace_id") or "")
        traj = client.get(f"/v1/tasks/{task_id}/trajectory", headers=ADMIN)
        rows = [json.loads(line) for line in traj.text.splitlines() if line.strip()]
        expected = f"tr-{task_id}"
        review_rows = [
            row for row in rows if row.get("kind") in ("review", "revision")
        ]
        tool_rows = [row for row in rows if row.get("kind") == "tool_call"]
        review_traces = {str(row.get("trace_id")) for row in review_rows}
        tool_traces = {str(row.get("trace_id")) for row in tool_rows}
        same = (
            trace_id == expected
            and bool(review_rows)
            and bool(tool_rows)
            and review_traces == {trace_id}
            and tool_traces == {trace_id}
        )
        per_task[name] = {
            "trace_id": trace_id,
            "expected": expected,
            "review_rows": len(review_rows),
            "tool_rows": len(tool_rows),
            "review_traces": sorted(review_traces),
            "tool_traces": sorted(tool_traces),
            "ok": same,
        }
        ok = ok and same
    return {"ok": ok, "per_task": per_task}


def collect_task_sessions(client: Any, result: dict[str, Any]) -> dict[str, Any]:
    """WP13-B1：逐任务核对「任务 ↔ DSH 会话」绑定（两个只读端点各取一次）。

    - `GET /v1/scenarios/tasks/{id}` 的 `sessions` 摘要；
    - `GET /v1/scenarios/tasks/{id}/sessions` 的完整证据列表；
    两者必须给出**同一组** `session_id`，且每个任务至少 1 个会话（DSH 路径下）。
    """
    per_task: dict[str, Any] = {}
    ok = True
    for name, task_id in result["tasks"].items():
        response = client.get(f"/v1/scenarios/tasks/{task_id}/sessions", headers=CLERK)
        detail = client.get(f"/v1/scenarios/tasks/{task_id}", headers=CLERK)
        sessions_body = response.json() if response.status_code == 200 else {}
        detail_body = detail.json() if detail.status_code == 200 else {}
        items = sessions_body.get("items") or []
        detail_sessions = detail_body.get("sessions") or []
        same_ids = [item.get("session_id") for item in items] == [
            item.get("session_id") for item in detail_sessions
        ]
        row = {
            "task_id": task_id,
            "sessions_status": int(response.status_code),
            "total": sessions_body.get("total"),
            "session_id": (sessions_body.get("session") or {}).get("session_id"),
            "generation_status": sessions_body.get("generation_status"),
            "detail_sessions": len(detail_sessions),
            "detail_generation_status": detail_body.get("generation_status"),
            "detail_dsh_session_id": detail_body.get("dsh_session_id"),
            "same_session_ids": bool(same_ids),
            "ok": bool(
                response.status_code == 200
                and int(sessions_body.get("total") or 0) >= 1
                and same_ids
                and (sessions_body.get("session") or {}).get("session_id")
            ),
        }
        per_task[name] = row
        ok = ok and row["ok"]
    return {"ok": bool(ok), "per_task": per_task}


def build_dsh_assertions(
    result: dict[str, Any],
    evidence: dict[str, Any],
    rt: Any,
    client: Any,
    dsh: dict[str, Any],
    mcp_probe: dict[str, Any],
    session_binding: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    assertions: list[dict[str, Any]] = []
    views = dict(result.get("final_views") or {})

    # ---- 1. 三场景 draft → submit → reject → revise → approve → final ----
    # 注意：`view["reviews"]` 只有人审裁决（reject/approve），**不含** submit 行；
    # 提交证据从 review 审计链的 `review.submitted` / `review.resubmitted` 取。
    per_scenario: dict[str, Any] = {}
    ok1 = True
    for name in ("S1", "S2", "S3"):
        view = views.get(name) or {}
        task_id = view.get("id")
        reviews = view.get("reviews") or []
        actions = [str(row.get("action")) for row in reviews]
        revisions = view.get("revisions") or []
        revised = [row for row in revisions if row.get("source") == "revised"]
        approve_revisions = [
            row.get("revision") for row in reviews if row.get("action") == "approve"
        ]
        submitted_rows = [
            row
            for row in evidence["audit"]
            if row.get("chain") == "review"
            and row.get("task_id") == task_id
            and row.get("kind") in ("review.submitted", "review.resubmitted")
        ]
        row = {
            "task_id": task_id,
            "state": view.get("state"),
            "final_revision": view.get("final_revision"),
            "actions": actions,
            "submit_events": len(submitted_rows),
            "submit_revisions": [
                (row_.get("fields") or {}).get("revision") for row_ in submitted_rows
            ],
            "has_submit": bool(submitted_rows),
            "has_reject": "reject" in actions,
            "has_approve": "approve" in actions,
            "revised_revisions": [item.get("revision") for item in revised],
            "approve_revisions": approve_revisions,
        }
        row["ok"] = bool(
            row["state"] == "final"
            and row["has_submit"]
            and row["has_reject"]
            and row["has_approve"]
            and row["revised_revisions"]
            and approve_revisions
            and row["final_revision"] == approve_revisions[-1]
        )
        per_scenario[name] = row
        ok1 = ok1 and row["ok"]
    assertions.append(
        {
            "id": 1,
            "name": "three_scenarios_full_review_cycle",
            "ok": bool(ok1),
            "detail": {
                "per_scenario": per_scenario,
                "caliber": (
                    "D3 口径：S1/S2/S3 **都**必须出现 reject 与 source=revised 的 revision，"
                    "旧版只强制 S2 驳回（S1/S3 仅在校验失败时驳回）；final 必须等于最后一次 "
                    "approve 的 revision。"
                ),
            },
        }
    )

    # ---- 2. final 只在 approved 后 + 未批准 finalize 的两条证据 ----
    per_scenario2: dict[str, Any] = {}
    ok2 = True
    for name in ("S1", "S2", "S3", "S2-restore"):
        view = views.get(name) or {}
        reviews = view.get("reviews") or []
        approves = [row for row in reviews if row.get("action") == "approve"]
        last_approve = approves[-1] if approves else {}
        final_revision = view.get("final_revision")
        row = {
            "state": view.get("state"),
            "final_revision": final_revision,
            "last_approve_revision": last_approve.get("revision"),
            "last_approve_decided_at": last_approve.get("decided_at"),
            "final_artifact": view.get("final_artifact"),
            "ok": bool(
                view.get("state") == "final"
                and final_revision
                and last_approve.get("revision") == final_revision
            ),
        }
        per_scenario2[name] = row
        ok2 = ok2 and row["ok"]
    denied = result.get("finalize_denied") or {}
    http_ok = bool(
        denied.get("status") == 409
        and denied.get("review_chain_ok") == "true"
        and int(denied.get("finalize_denied_events") or 0) >= 1
    )
    mcp_ok = bool(mcp_probe.get("ok"))
    assertions.append(
        {
            "id": 2,
            "name": "final_only_after_approved_and_finalize_denied",
            "ok": bool(ok2 and http_ok and mcp_ok),
            "detail": {
                "per_scenario": per_scenario2,
                "finalize_denied_http": {
                    "ok": http_ok,
                    **denied,
                },
                "mcp_tool_surface_probe": {
                    "ok": mcp_ok,
                    "has_biz_finalize": mcp_probe.get("has_biz_finalize"),
                    "unknown_tool": mcp_probe.get("unknown_tool"),
                    "call": mcp_probe.get("call"),
                    "tools": mcp_probe.get("tools"),
                    "evidence": "mcp-probe.ndjson",
                },
                "caliber": (
                    "D3 口径：除 final 必须等于最后一次 approve 的 revision 外，另加两条"
                    "越权证据 —— (a) pending_review 状态经 HTTP POST /finalize → 409 且"
                    "review 链落 finalize.denied；(b) MCP 客户端直连业务服务器，工具面里"
                    "没有 biz_finalize，直调返回 unknown_tool。旧版断言 2 只比对"
                    "review.decided 与 review 轨迹条数。"
                ),
            },
        }
    )

    # ---- 3. 每个业务写工具：1 行 tool_calls + 1 条 kind="tool_call" 轨迹 ----
    accounting = _write_accounting(rt, result, DSH_WRITE_TOOLS)
    assertions.append(
        {
            "id": 3,
            "name": "one_write_one_tool_call_one_trajectory",
            "ok": bool(accounting["ok"]),
            "detail": {
                **accounting,
                "caliber": (
                    "D3 口径：DSH 模式下统计业务写工具 "
                    "biz.draft.write / biz.draft.submit / biz.revision.revise；1:1 只比对"
                    "「tool_calls 行数 == 非 dedup 的 kind=tool_call 轨迹条数」。"
                    "幂等重放只记一行 tool_calls + 1 条 dedup_hit=true 轨迹，不当作第二次"
                    "业务写（dedup 轨迹单列在 dedup_trajectory，不参与 1:1）。"
                    "旧模式统计 scenario.write_artifact。"
                ),
            },
        }
    )

    # ---- 4. review 链 + gov 链分别 verify_chain，且同一 trace_id 关联 ----
    gov_ok, gov_broken = rt.audit.verify_chain()
    trace_info = _trace_linking(client, result)
    review_ok = bool(evidence.get("review_chain_ok"))
    assertions.append(
        {
            "id": 4,
            "name": "dual_chains_ok_and_trace_linked",
            "ok": bool(review_ok and gov_ok and trace_info["ok"]),
            "detail": {
                "review_chain_ok": review_ok,
                "gov_chain_ok": bool(gov_ok),
                "gov_first_broken_seq": gov_broken,
                "trace": trace_info,
                "caliber": (
                    "两条链各自 verify_chain：review 链取 `X-Chain-Ok` 头，gov 链取 "
                    "`rt.audit.verify_chain()`；同一 trace_id 的关联用任务视图 trace_id 与"
                    "轨迹（review/revision 行 + tool_call 行）的 trace_id 逐任务比对。"
                ),
            },
        }
    )

    # ---- 5. DSH 事件数 ≥ 工具调用数（--json 不丢） ----
    sessions = dsh.get("sessions") or []
    per_session = [
        {
            "task_id": item.get("task_id"),
            "stage": item.get("stage"),
            "events": item.get("events"),
            "event_lines": item.get("event_lines"),
            "tool_calls": item.get("tool_calls"),
            "ok": bool(
                int(item.get("events") or 0) >= int(item.get("tool_calls") or 0)
                and int(item.get("event_lines") or 0) >= int(item.get("events") or 0)
            ),
        }
        for item in sessions
    ]
    events_total = int(dsh.get("events_total") or 0)
    tool_calls_total = int(dsh.get("tool_calls_total") or 0)
    ok5 = bool(
        sessions
        and all(item["ok"] for item in per_session)
        and events_total >= tool_calls_total
    )
    assertions.append(
        {
            "id": 5,
            "name": "dsh_events_not_lost_vs_tool_calls",
            "ok": ok5,
            "detail": {
                "sessions": per_session,
                "events_total": events_total,
                "tool_calls_total": tool_calls_total,
                "caliber": (
                    "D3 口径：DSH `--json` 的 stdout 事件行数（event_lines）≥ 解析出的事件数"
                    "（events）≥ 工具调用数（tool_calls），逐会话都成立；旧版断言 5 是 S1"
                    "引用逐字命中，本任务书把它移到 C5 口径、DSH 模式改用事件完整性。"
                ),
            },
        }
    )

    # ---- 6. 任务 ↔ DSH 会话绑定（WP13-B1） ----
    binding = session_binding or {"ok": False, "per_task": {}}
    assertions.append(
        {
            "id": 6,
            "name": "task_session_binding",
            "ok": bool(binding.get("ok")),
            "detail": {
                **binding,
                "caliber": (
                    "WP13-B1：每个任务在 `GET /tasks/{id}` 的 `sessions` 摘要与 "
                    "`GET /tasks/{id}/sessions` 的完整列表里给出**同一组** session_id，"
                    "且至少 1 个 DSH 会话；无会话/不可见一律判失败，不回退夹具。"
                ),
            },
        }
    )
    return assertions


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="C5/D3 场景 e2e")
    parser.add_argument(
        "--engine",
        choices=["dsh", "mock", "real"],
        default="dsh",
        help=(
            "dsh=真实 DSH headless（默认/产品口径）；mock=仅 CI/断网；"
            "real=6017 直连，dev-only（需 --dev-real）"
        ),
    )
    parser.add_argument(
        "--dev-real",
        action="store_true",
        help="显式允许 --engine real（dev-only 对照实验；也可用环境变量 GOV_DEV_REAL=1）",
    )
    parser.add_argument("--scenario", default="all", help="v0 只支持 all")
    parser.add_argument("--out", default=str(ROOT / "runs" / "e2e"))
    parser.add_argument("--run-id", default="")
    parser.add_argument("--base-url", default="http://127.0.0.1:6017")
    parser.add_argument("--model", default="moe-a3b")
    parser.add_argument("--dsh-home", default=str(ROOT / "dsh" / "dsh-home"))
    parser.add_argument("--dsh-profile", default="biz")
    parser.add_argument("--dsh-timeout", type=float, default=180.0)
    args = parser.parse_args(argv)

    if args.scenario != "all":
        print(
            f"[e2e] --scenario 只支持 all（v0）；收到 {args.scenario!r}。"
            "S1/S2/S3 与 restore 流程是一体的，v0 不支持单场景选择。",
            file=sys.stderr,
        )
        return 2

    run_id = args.run_id or datetime.now().strftime("%Y%m%dT%H%M%S")
    out = Path(args.out)
    run_dir = out / run_id
    if run_dir.exists():
        print(f"[e2e] run dir exists: {run_dir}", file=sys.stderr)
        return 2

    # WP13-B1：引擎角色门禁。产品口径只有 dsh；mock 仅 CI；real 仅显式 dev 对照。
    dev_real = bool(
        args.dev_real
        or str(os.environ.get("GOV_DEV_REAL") or "").strip() in ("1", "true", "True")
    )
    engine_role = {"dsh": "product", "mock": "ci", "real": "dev"}[args.engine]
    if args.engine == "real" and not dev_real:
        print(
            "[e2e] --engine real 是 dev-only 对照实验，不是产品路径（无 DSH 会话证据）；"
            "确需对照请显式加 --dev-real（或设 GOV_DEV_REAL=1）",
            file=sys.stderr,
        )
        return 2
    if args.engine == "mock":
        print(
            "[e2e] --engine mock 仅用于 CI/断网演示：引擎是 MockEngine，"
            "结果不代表模型能力、也不是产品证据。",
            file=sys.stderr,
        )
    if args.engine in ("real", "dsh") and not engine_health(args.base_url):
        print(
            f"[e2e] --engine {args.engine} but engine not healthy at {args.base_url}/health; "
            "refusing to pretend real. Start the engine, or run --engine mock explicitly "
            "for CI/offline only.",
            file=sys.stderr,
        )
        return 2
    if args.engine == "dsh":
        if not Path(
            args.dsh_home, "profiles", args.dsh_profile, "cordis.patch.yml"
        ).is_file():
            print(
                f"[e2e] DSH profile missing: {args.dsh_home}/profiles/{args.dsh_profile} "
                "(file cordis.patch.yml). Run `python dsh/setup_home.py` first; "
                "refusing to run dsh without a profile.",
                file=sys.stderr,
            )
            return 2

    run_dir.mkdir(parents=True, exist_ok=False)
    runtime_dir = run_dir / "runtime"
    requests_path = run_dir / "requests.jsonl"
    http_path = run_dir / "http.ndjson"
    started = time.monotonic()
    summary: dict[str, Any] = {
        "run_id": run_id,
        "created_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
        "engine_requested": args.engine,
        "result": "fail",
    }

    engine: Any = None
    generator: Any = None
    rt: Any = None
    try:
        if args.engine == "real":
            engine = OpenAICompatibleEngine(
                base_url=args.base_url,
                model=args.model,
                requests_path=requests_path,
            )
            clock: Any = SystemClock()
            generator = RealGenerator(engine=engine, clock=clock)
            scenario_options = ScenarioOptions(generator=generator)
        elif args.engine == "mock":
            engine = MockEngine(requests_path=requests_path)
            clock = FakeClock(datetime(2026, 11, 27, 9, 0, 0))
            generator = RealGenerator(engine=engine, clock=clock)
            scenario_options = ScenarioOptions(generator=generator)
        else:
            clock = SystemClock()
            # DSH 生成器在**起服之后**构造（要真实端口），服务侧用工厂懒取。
            holder: dict[str, Any] = {}
            scenario_options = ScenarioOptions(
                generator_factory=lambda _rt: holder["generator"],
                # WP13-B1：任务详情/`/tasks/{id}/sessions` 的证据根目录与
                # `DSHGenerator(run_dir=run_dir)` 的落盘位置同源。
                dsh_evidence_root=run_dir,
            )

        rt = build_runtime(runtime_dir, clock=clock, policy_path=SCENARIO_POLICY)
        app = create_app(
            rt,
            api_keys=DEV_KEYS,
            openapi_out=None,
            scenario_options=scenario_options,
        )
        # D1：旁路记录每个 HTTP 请求（不改变请求/响应语义，只多一条 http.ndjson）
        recorder = HttpRecorder(app, http_path)
        extra_summary: dict[str, Any] = {}

        if args.engine == "dsh":
            import httpx

            from scenarios.dsh_generator import DSHGenerator

            with serve_uvicorn(recorder) as base_url:
                with httpx.Client(base_url=base_url, timeout=600.0) as http_client:
                    generator = DSHGenerator(
                        http_client,
                        run_dir=run_dir,
                        api_base=base_url,
                        python_exe=sys.executable,
                        profile=args.dsh_profile,
                        dsh_home=args.dsh_home,
                        timeout_s=args.dsh_timeout,
                        session_tag=run_id,
                    )
                    holder["generator"] = generator
                    reviewer = Reviewer(
                        http_client, clerk_headers=CLERK, reviewer_headers=REVIEWER
                    )
                    result = run_flows(http_client, reviewer, run_id, dsh_mode=True)
                    # D3 断言 2 第二条证据：MCP 客户端直连业务服务器，biz_finalize 不存在
                    mcp_probe = probe_mcp_unregistered_tool(
                        python_exe=sys.executable,
                        server_path=ROOT / "mcp" / "business_server.py",
                        api_base=base_url,
                        run_dir=run_dir,
                        cwd=ROOT,
                    )
                    result["mcp_probe"] = mcp_probe
                    final_views = {
                        name: http_client.get(
                            f"/v1/scenarios/tasks/{task_id}", headers=CLERK
                        ).json()
                        for name, task_id in result["tasks"].items()
                    }
                    result["final_views"] = final_views
                    # WP13-B1：任务 ↔ DSH 会话绑定证据（两个只读端点交叉核对）
                    session_binding = collect_task_sessions(http_client, result)
                    result["session_binding"] = session_binding
                    evidence = collect_evidence(
                        http_client, run_dir, result, rt, engine, generator
                    )
                    dsh_summary = {
                        "sessions": list(getattr(generator, "sessions", []) or []),
                        "events_total": sum(
                            int(item.get("events") or 0)
                            for item in getattr(generator, "sessions", []) or []
                        ),
                        "tool_calls_total": sum(
                            int(item.get("tool_calls") or 0)
                            for item in getattr(generator, "sessions", []) or []
                        ),
                        "task_session_binding": session_binding,
                    }
                    assertions = build_dsh_assertions(
                        result,
                        evidence,
                        rt,
                        http_client,
                        dsh_summary,
                        result.get("mcp_probe") or {},
                        session_binding,
                    )
            top_level_note = write_dsh_top_level_copies(run_dir, dsh_summary["sessions"])
            if top_level_note:
                dsh_summary["top_level_note"] = top_level_note
            engine_fields = {
                "engine": "dsh",
                "model": "dsh/moe-a3b",
                "mock": False,
                "engine_describe": generator.describe(),
                "requests": len(dsh_summary["sessions"]),
            }
            extra_summary = {
                "scenario": args.scenario,
                "dsh": dsh_summary,
                "finalize_denied": result.get("finalize_denied"),
                "mcp_tool_surface_probe": {
                    "ok": (result.get("mcp_probe") or {}).get("ok"),
                    "has_biz_finalize": (result.get("mcp_probe") or {}).get("has_biz_finalize"),
                    "unknown_tool": (result.get("mcp_probe") or {}).get("unknown_tool"),
                    "evidence": "mcp-probe.ndjson",
                },
            }
        else:
            client = TestClient(recorder)
            reviewer = Reviewer(
                client, clerk_headers=CLERK, reviewer_headers=REVIEWER
            )
            result = run_flows(client, reviewer, run_id)
            final_views = {
                name: client.get(
                    f"/v1/scenarios/tasks/{task_id}", headers=CLERK
                ).json()
                for name, task_id in result["tasks"].items()
            }
            result["final_views"] = final_views
            evidence = collect_evidence(client, run_dir, result, rt, engine, generator)
            assertions = build_assertions(result, evidence, rt, load_fixture("s1_demo.json")["input"])
            engine_fields = {
                "engine": engine.name,
                "model": engine.name,
                "mock": bool((engine.describe() or {}).get("mock")),
                "engine_describe": engine.describe(),
                "requests": engine.requests.count,
            }

        result_ok = all(item["ok"] for item in assertions)

        # E193（eval-v1 删除后）：e2e 只产出**闭环/结构**证据，不再自算评测分数。
        # 评分由 s3-eval 的真实评测集承担；这里的 format_check / consistency
        # 是输出契约门禁的结构结论，不是分数、也不与历史分数可比。

        task_summaries: dict[str, Any] = {}
        for name, view in final_views.items():
            revisions = view.get("revisions") or []
            head = view.get("head") or {}
            task_summaries[name] = {
                "task_id": view["id"],
                "scenario": view["scenario_key"],
                "scenario_name": view["scenario_name"],
                "state": view["state"],
                "current_revision": view["current_revision"],
                "final_revision": view["final_revision"],
                "final_artifact": view.get("final_artifact"),
                "validation": head.get("validation"),
                "reviews": [
                    {
                        "id": row.get("id"),
                        "action": row.get("action"),
                        "revision": row.get("revision"),
                        "reviewer_id": row.get("reviewer_id"),
                        "reason_code": row.get("reason_code"),
                        "decided_at": row.get("decided_at"),
                    }
                    for row in view.get("reviews", [])
                ],
                "revisions": [
                    {
                        "revision": row.get("revision"),
                        "parent_revision": row.get("parent_revision"),
                        "source": row.get("source"),
                        "restored_from": row.get("restored_from"),
                        "content_digest": row.get("content_digest"),
                    }
                    for row in revisions
                ],
                "restored_from": head.get("restored_from"),
                "format_check": (
                    (head.get("output") or {}).get("format_check")
                    if view["scenario_key"] == "S2"
                    else None
                ),
                "consistency": (
                    (head.get("output") or {}).get("consistency")
                    if view["scenario_key"] == "S3"
                    else None
                ),
                "citation_check": (
                    (head.get("output") or {}).get("citation_check")
                    if view["scenario_key"] == "S1"
                    else None
                ),
            }

        file_map: dict[str, Any] = {}
        candidates = [
            requests_path,
            run_dir / "events.ndjson",
            run_dir / "audit.ndjson",
            run_dir / "trajectory.ndjson",
            http_path,
            *evidence["final_files"],
        ]
        if args.engine == "dsh":
            candidates.extend(
                [
                    run_dir / "review_audit.ndjson",
                    run_dir / "exec-audit.ndjson",
                    run_dir / "approval-audit.ndjson",
                    run_dir / "mcp-links.ndjson",
                    run_dir / "mcp-probe.ndjson",
                    run_dir / "mcp-probe-server.log",
                ]
            )
            dsh_root = run_dir / "dsh"
            if dsh_root.is_dir():
                candidates.extend(
                    sorted(path for path in dsh_root.rglob("*") if path.is_file())
                )
        for path in candidates:
            if path.is_file():
                key = (
                    str(path.relative_to(run_dir))
                    if path.is_relative_to(run_dir)
                    else str(path)
                )
                file_map[key] = {
                    "size": path.stat().st_size,
                    "sha256": sha256_file(path),
                }

        summary.update(
            {
                **engine_fields,
                # WP13-B1：引擎角色（product=dsh / ci=mock / dev=real），供报告与门禁复核
                "engine_role": engine_role,
                "prompt_versions": PROMPT_VERSIONS,
                "policy_fingerprint": rt.policy.fingerprint,
                "review_policy_version": REVIEW_POLICY_VERSION,
                "boundary": snapshot(),
                "tasks": task_summaries,
                "assertions": assertions,
                "review_chain_ok": evidence["review_chain_ok"],
                "counts": {
                    "tasks": len(task_summaries),
                    "reviews": sum(
                        len(item.get("reviews") or []) for item in task_summaries.values()
                    ),
                    "events": len(evidence["events"]),
                    "audit": len(evidence["audit"]),
                    "trajectory": len(evidence["trajectory"]),
                    "final_files": len(evidence["final_files"]),
                },
                "files": file_map,
                "s1_attempts": result.get("s1_attempts"),
                "rejected": result.get("rejected"),
                "result": "pass" if result_ok else "fail",
                "duration_s": round(time.monotonic() - started, 2),
                **extra_summary,
            }
        )
        write_json(run_dir / "summary.json", summary)
        print(json.dumps(
            {
                "run_id": run_id,
                "engine": summary["engine"],
                "mock": summary["mock"],
                "result": summary["result"],
                "assertions": [
                    {"id": item["id"], "name": item["name"], "ok": item["ok"]}
                    for item in assertions
                ],
                "summary": str(run_dir / "summary.json"),
            },
            ensure_ascii=False,
            indent=2,
        ))
        return 0 if result_ok else 1
    except Exception as exc:  # noqa: BLE001 - e2e 需要留下失败现场
        summary["error"] = f"{type(exc).__name__}: {exc}"
        summary["traceback"] = traceback.format_exc()[-4000:]
        summary["engine"] = getattr(engine, "name", None) or (
            "dsh" if args.engine == "dsh" else None
        )
        if args.engine == "dsh":
            if generator is not None:
                sessions = list(getattr(generator, "sessions", []) or [])
                summary["dsh"] = {
                    "sessions": sessions,
                    "events_total": sum(int(item.get("events") or 0) for item in sessions),
                    "tool_calls_total": sum(
                        int(item.get("tool_calls") or 0) for item in sessions
                    ),
                }
                summary["requests"] = len(sessions)
            else:
                summary["requests"] = 0
        else:
            summary["requests"] = getattr(getattr(engine, "requests", None), "count", 0)
        summary["result"] = "fail"
        summary["duration_s"] = round(time.monotonic() - started, 2)
        write_json(run_dir / "summary.json", summary)
        print(f"[e2e] FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1
    finally:
        if rt is not None:
            rt.close()


if __name__ == "__main__":
    raise SystemExit(main())
