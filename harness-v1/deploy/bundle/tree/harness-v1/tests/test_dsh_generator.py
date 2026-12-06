"""D3 验收：`DSHGenerator` + committed 分支 + `run_task` 落盘/定位 + e2e 参数校验。

**不真跑模型、不真起 DSH**：`dsh.run_task._execute` 被替换成"假 DSH"——它按 prompt 里
的契约参数（task_id / revision / assemble / `_dsh` 令牌）**真的**去调同一份
`mcp/business_server.py` 的业务函数（HTTP 注入 `TestClient`，与 D2 的测试同口径），
再把 `tool_call` / `tool_result` 写成 JSONL 交回 `run_task.run` 的**真实**落盘、事件
解析、session 定位逻辑。因此这里验的是"契约 + 解析 + committed 分支"，不是模型能力。

覆盖（对应任务书 §1.9）：
1. `committed=True` 时 `create()` 不再二次落稿（`scenario.write_artifact` == 0，`biz.draft.write` == 1）；
2. `revise()` committed 分支同样不二次落稿；
3. `GenerationResult` 新字段默认值不改变旧行为；
4. DSH 非 0 / 超时 → `GenerationError`（API 502），不伪造成功；
5. 拿不到 task_id / 拿不到 revision → `GenerationError`；
6. session 定位失败 → `session_path=None` 且 `meta.session_locate_error` 非空；
7. `_dsh` 出现在 prompt 样例与 `run_task` 落盘 meta 里；
8. `--engine dsh` 的 `_scenario` 参数校验（非 `all` → exit 2）。
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import datetime
from pathlib import Path

import pytest

from gov_harness.cli import build_runtime
from gov_harness.models import FakeClock, SeqIdGen
from gov_harness.trajectory import read_trajectory

from api.app import create_app
from api.scenarios import ScenarioOptions
from scenarios import dsh_generator as dsh_generator_module
from scenarios.artifacts import SCENARIO_POLICY
from scenarios.dsh_generator import DSHGenerator, tool_results
from scenarios.e2e import run_e2e
from scenarios.generator import FixtureGenerator, GenerationError, GenerationResult

from dsh import run_task, setup_home as setup_home_module

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "scenarios" / "e2e" / "fixtures"
SERVER_PATH = ROOT / "mcp" / "business_server.py"
KEYS = {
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


# ---------------------------------------------------------------------------
# 夹具
# ---------------------------------------------------------------------------
def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def load_server():
    """从文件加载 `mcp/business_server.py`（`mcp/` 是脚本目录，不是包）。"""
    name = "d3_business_server"
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.util.spec_from_file_location(name, SERVER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def content_for(scenario_key: str, *, assemble: bool = True) -> str:
    """假 DSH "写"出来的正文（取夹具样例，口径与 validators 兼容）。"""
    if scenario_key == "S2":
        data = fixture("s2_demo.json")
        if not assemble:
            return str(data["mock"]["raw"])
        return str(data["sample_output"]["draft_md"])
    if scenario_key == "S1":
        sample = fixture("s1_demo.json")["sample_output"]
        return json.dumps(
            {
                "refused": False,
                "answer": str(sample["answer_md"]).split("依据：")[0].strip(),
                "citations": sample["citations"],
                "refusal_reason": None,
            },
            ensure_ascii=False,
        )
    sample = fixture("s3_demo.json")["sample_output"]
    return json.dumps(
        {
            "topics": sample["topics"],
            "decisions": sample["decisions"],
            "action_items": sample["action_items"],
            "attendees": sample["attendees"],
        },
        ensure_ascii=False,
    )


_CONTRACT_RE = re.compile(
    r'task_id\s*=\s*"(?P<task_id>[^"]+)"[\s\S]{0,200}?'
    r"revision\s*=\s*(?P<revision>\d+)[\s\S]{0,100}?"
    r"assemble\s*=\s*(?P<assemble>true|false)[\s\S]{0,200}?"
    r'_dsh\s*=\s*\{"session_id":\s*"(?P<token>[^"]+)",\s*"call_id":\s*"(?P<call_id>[^"]+)"\}'
)


def parse_contract(prompt: str) -> dict:
    match = _CONTRACT_RE.search(prompt)
    assert match is not None, "prompt 里没有 _dsh 契约块"
    scenario = re.search(r"^# (S[123]) ", prompt, re.M)
    assert scenario is not None, "prompt 里没有场景标识"
    revise = "mcp__business__biz_revision_revise`：" in prompt or (
        "3. 调 `mcp__business__biz_revision_revise`" in prompt
    )
    return {
        "task_id": match.group("task_id"),
        "revision": int(match.group("revision")),
        "assemble": match.group("assemble") == "true",
        "token": match.group("token"),
        "call_id": match.group("call_id"),
        "scenario": scenario.group(1),
        "stage": "revise" if revise else "initial",
    }


class FakeDSH:
    """替换 `run_task._execute`：按 prompt 契约真的调业务 MCP，再把事件写回 stdout。"""

    def __init__(
        self,
        server,
        client,
        *,
        exit_code: int = 0,
        timed_out: bool = False,
        omit_task_id: bool = False,
        ghost_write: bool = False,
        write_session: bool = True,
        stderr: bytes = b"",
    ) -> None:
        self.server = server
        self.client = client
        self.exit_code = exit_code
        self.timed_out = timed_out
        self.omit_task_id = omit_task_id
        self.ghost_write = ghost_write
        self.write_session = write_session
        self.stderr = stderr
        self.calls: list[dict] = []
        self.prompts: list[str] = []
        self._seq = 0

    # -- run_task._execute 的签名 -------------------------------------
    def __call__(self, command, *, cwd, env, prompt_bytes, timeout_s):
        self._seq += 1
        prompt = prompt_bytes.decode("utf-8")
        self.prompts.append(prompt)
        session_id = f"session-test-{self._seq:04d}"
        if self.timed_out:
            return b"", b"timeout", -1, True, "", 0.01
        if self.exit_code != 0:
            stdout = json.dumps({"type": "session", "sessionId": session_id}) + "\n"
            return stdout.encode("utf-8"), self.stderr or b"boom", self.exit_code, False, "", 0.01
        contract = parse_contract(prompt)
        self.calls.append(contract)
        write_result = self._act(contract)
        payload = dict(write_result)
        if self.omit_task_id:
            payload.pop("task_id", None)
        events = [
            {"type": "session", "sessionId": session_id, "cwd": str(cwd)},
            {"type": "status", "phase": "turn_start", "turn": 1},
            {
                "type": "tool_call",
                "callId": "call-read",
                "tool": "mcp__business__biz_read_context",
                "input": {"scenario": contract["scenario"]},
            },
            {
                "type": "tool_result",
                "callId": "call-read",
                "status": "completed",
                "result": json.dumps(
                    {"ok": True, "tool": "biz.read_context", "read_only": True},
                    ensure_ascii=False,
                ),
            },
            {
                "type": "tool_call",
                "callId": "call-write",
                "tool": (
                    "mcp__business__biz_revision_revise"
                    if contract["stage"] == "revise"
                    else "mcp__business__biz_draft_write"
                ),
                "input": {
                    "task_id": contract["task_id"],
                    "revision": contract["revision"],
                    "_dsh": {"session_id": contract["token"], "call_id": contract["call_id"]},
                },
            },
            {
                "type": "tool_result",
                "callId": "call-write",
                "status": "completed",
                "result": json.dumps(payload, ensure_ascii=False),
            },
            {
                "type": "tool_call",
                "callId": "call-submit",
                "tool": "mcp__business__biz_draft_submit",
                "input": {"task_id": contract["task_id"], "_dsh": {"session_id": contract["token"]}},
            },
            {
                "type": "tool_result",
                "callId": "call-submit",
                "status": "completed",
                "result": json.dumps({"ok": True, "tool": "biz.draft.submit"}),
            },
            {"type": "text", "text": "DONE"},
            {"type": "final", "reason": "completed"},
        ]
        if self.write_session:
            self._write_session(env, session_id)
        stdout = "\n".join(json.dumps(item, ensure_ascii=False) for item in events) + "\n"
        return stdout.encode("utf-8"), self.stderr, 0, False, "", 0.02

    # -- 内部 ---------------------------------------------------------
    def _act(self, contract: dict) -> dict:
        self.server.set_http_client(self.client)
        dsh = {"session_id": contract["token"], "call_id": contract["call_id"]}
        if contract["stage"] == "revise":
            status = self.server.biz_task_status(task_id=contract["task_id"])
            assert status["ok"] is True, status
        if self.ghost_write:
            # 事件里报了一个"写过"的结果，但库里没有 revision（模拟断链）
            return {"ok": True, "task_id": contract["task_id"], "revision": contract["revision"]}
        if self.omit_task_id:
            # 事件不暴露 task_id（解析不到 → GenerationError），库里也没有写
            return {"ok": True, "revision": contract["revision"]}
        content = content_for(contract["scenario"], assemble=contract["assemble"])
        if contract["stage"] == "revise":
            result = self.server.biz_revision_revise(
                task_id=contract["task_id"],
                content=content,
                new_revision=contract["revision"],
                assemble=contract["assemble"],
                _dsh=dsh,
            )
        else:
            result = self.server.biz_draft_write(
                task_id=contract["task_id"],
                content=content,
                revision=contract["revision"],
                assemble=contract["assemble"],
                source="generated",
                _dsh=dsh,
            )
        assert result["ok"] is True, result
        if contract["scenario"] == "S2":
            validate = self.server.biz_draft_validate(
                scenario="S2",
                task_id=contract["task_id"],
                content=content,
                assemble=contract["assemble"],
                _dsh=dsh,
            )
            assert validate["ok"] is True, validate
        submit = self.server.biz_draft_submit(
            task_id=contract["task_id"], revision=contract["revision"], _dsh=dsh
        )
        assert submit["ok"] is True, submit
        return result

    @staticmethod
    def _write_session(env: dict, session_id: str) -> None:
        root = Path(env["DSH_HOME"]) / "sessions" / "ws-test" / session_id
        root.mkdir(parents=True, exist_ok=True)
        (root / "session.v4.jsonl").write_text(
            "\n".join(
                json.dumps(item)
                for item in [
                    {"type": "session", "seq": 1, "time": 1},
                    {"type": "turn/start", "seq": 2, "time": 2},
                    {"type": "turn/end", "seq": 3, "time": 3},
                ]
            )
            + "\n",
            encoding="utf-8",
        )


# ---------------------------------------------------------------------------
# 服务 / 客户端夹具
# ---------------------------------------------------------------------------
@pytest.fixture()
def server(monkeypatch, tmp_path):
    module = load_server()
    monkeypatch.setenv("BIZ_API_BASE", "http://business.api.local")
    monkeypatch.setenv("BIZ_API_KEY", "clerk-key")
    monkeypatch.setenv("BIZ_RUN_DIR", str(tmp_path / "biz-run"))
    monkeypatch.setenv("BIZ_LINKS_PATH", str(tmp_path / "biz-run" / "mcp-links.ndjson"))
    monkeypatch.setenv("BIZ_TASK_TIMEOUT_MS", "60000")
    try:
        yield module
    finally:
        module.set_http_client(None)


def build_client(tmp_path, *, generator: DSHGenerator | None = None) -> tuple:
    """建 rt + app + TestClient（`generator` 为 None 时用夹具生成器）。"""
    rt = build_runtime(
        tmp_path / "rt",
        clock=FakeClock(datetime(2026, 11, 27, 9, 0, 0)),
        ids=SeqIdGen(),
        policy_path=SCENARIO_POLICY,
    )
    if generator is None:
        options = ScenarioOptions(generator=FixtureGenerator())
    else:
        options = ScenarioOptions(generator=generator)
    app = create_app(rt, api_keys=KEYS, openapi_out=None, scenario_options=options)
    from fastapi.testclient import TestClient

    client = TestClient(app)
    return rt, client


def make_generator(client, tmp_path, fake: FakeDSH, **kwargs) -> DSHGenerator:
    home = tmp_path / "dsh-home"
    (home / "sessions").mkdir(parents=True, exist_ok=True)
    return DSHGenerator(
        client,
        run_dir=tmp_path / "run",
        api_base="http://testserver",
        dsh_home=home,
        timeout_s=30,
        session_tag="test",
        ensure_home=False,
        runner=run_task.run,
        **kwargs,
    )


# ---------------------------------------------------------------------------
# 1/3/7：create() committed 分支 + 旧路径默认值 + _dsh 证据
# ---------------------------------------------------------------------------
def test_committed_create_skips_second_write(monkeypatch, tmp_path, server) -> None:
    rt, client = build_client(tmp_path)
    fake = FakeDSH(server, client)
    monkeypatch.setattr(dsh_generator_module.run_task, "_execute", fake)
    generator = make_generator(client, tmp_path, fake)
    # 用真实服务（而不是裸生成器）走一遍 create：验证 committed 分支不再二次落稿
    service = client.app.state.gov.scenarios.service()
    service._generator = generator
    s1 = fixture("s1_demo.json")["input"]
    payload = service.create(
        scenario_key="S1",
        input_data=s1,
        actor=_clerk_subject(),
    )
    assert payload["task_id"].startswith("task-")
    assert payload["revision"] == 1
    assert payload["model"] == "dsh" and payload["mock"] is False
    assert payload["idempotent_replay"] is False
    writes = [row for row in rt.store.list_tool_calls(task_id=payload["task_id"])]
    tools = sorted(row["tool"] for row in writes)
    assert tools == ["biz.draft.submit", "biz.draft.write"], tools
    assert all(row["tool"] != "scenario.write_artifact" for row in writes)
    assert len([row for row in writes if row["tool"] == "biz.draft.write"]) == 1
    # 一次业务写 = 1 行 tool_calls + 1 条 kind=tool_call 轨迹
    records = read_trajectory(rt.trajectory.path, task_id=payload["task_id"])
    assert len([row for row in records if row.get("kind") == "tool_call"]) == 2
    assert generator.sessions and generator.sessions[0]["stage"] == "initial"


def test_committed_create_keeps_pending_review_and_links(monkeypatch, tmp_path, server) -> None:
    rt, client = build_client(tmp_path)
    fake = FakeDSH(server, client)
    monkeypatch.setattr(dsh_generator_module.run_task, "_execute", fake)
    generator = make_generator(client, tmp_path, fake)
    service = client.app.state.gov.scenarios.service()
    service._generator = generator
    payload = service.create(
        scenario_key="S2",
        input_data=fixture("s2_demo.json")["input"],
        actor=_clerk_subject(),
        assemble=True,
    )
    view = service.get_task(payload["task_id"], _clerk_subject())
    assert view["state"] == "pending_review"
    assert payload["review_id"] == (view.get("pending_review") or {}).get("id")
    import os

    links_path = Path(os.environ["BIZ_LINKS_PATH"])
    links = [json.loads(line) for line in links_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    write_links = [row for row in links if row["tool"] == "biz.draft.write"]
    assert len(write_links) == 1
    assert write_links[0]["join_kind"] == "exact"
    assert write_links[0]["dsh_session_id"] == fake.calls[0]["token"]
    assert write_links[0]["dsh_call_id"] == f"{payload['task_id']}:r1"


def test_committed_revise_skips_second_write(monkeypatch, tmp_path, server) -> None:
    rt, client = build_client(tmp_path)
    fake = FakeDSH(server, client)
    monkeypatch.setattr(dsh_generator_module.run_task, "_execute", fake)
    generator = make_generator(client, tmp_path, fake)
    service = client.app.state.gov.scenarios.service()
    service._generator = generator
    actor = _clerk_subject()
    created = service.create(
        scenario_key="S2",
        input_data=fixture("s2_demo.json")["input"],
        actor=actor,
        assemble=False,
    )
    task_id = created["task_id"]
    view = service.get_task(task_id, actor)
    if view["state"] != "pending_review":
        service.submit(task_id, actor)
        view = service.get_task(task_id, actor)
    pending = view["pending_review"]
    service.decide(
        pending["id"],
        _reviewer_subject(),
        decision="reject",
        reason_code="要素缺失",
        reason_text="缺少标准联系方式块（联系人/联系电话）",
    )
    revised = service.revise(task_id, actor, mode="regenerate", assemble=True)
    assert revised["revision"] == 2
    assert revised["model"] == "dsh"
    rows = [row["tool"] for row in rt.store.list_tool_calls(task_id=task_id)]
    assert rows.count("biz.revision.revise") == 1
    assert rows.count("biz.draft.write") == 1
    assert "scenario.write_artifact" not in rows
    assert fake.calls[-1]["stage"] == "revise"
    assert fake.calls[-1]["task_id"] == task_id
    assert fake.calls[-1]["revision"] == 2


def test_generation_result_defaults_keep_legacy_behavior(monkeypatch, tmp_path, server) -> None:
    defaults = GenerationResult(
        content="x",
        output={},
        validation={"ok": True, "issues": []},
        request_id="r",
        prompt_version="v",
        prompt_fingerprint="f",
    )
    assert defaults.committed is False
    assert defaults.task_id == ""
    rt, client = build_client(tmp_path)  # 夹具生成器 = 旧路径
    service = client.app.state.gov.scenarios.service()
    payload = service.create(
        scenario_key="S2",
        input_data=fixture("s2_demo.json")["input"],
        actor=_clerk_subject(),
        assemble=True,
    )
    rows = [row["tool"] for row in rt.store.list_tool_calls(task_id=payload["task_id"])]
    assert rows == ["scenario.write_artifact"]
    assert payload["mock"] is True


# ---------------------------------------------------------------------------
# 2/4/5：失败口径（非 0 / 超时 / 拿不到 task_id / 拿不到 revision）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("fake_kwargs", "expected_status", "expected_code", "expected_reason"),
    [
        ({"exit_code": 1}, 502, "upstream_unavailable", "dsh_session_failed"),
        ({"timed_out": True}, 504, "tool_timeout", "dsh_timeout"),
        ({"omit_task_id": True}, 502, "upstream_unavailable", "dsh_session_failed"),
        ({"ghost_write": True}, 502, "upstream_unavailable", "dsh_session_failed"),
    ],
    ids=["exit_code_1", "timed_out", "no_task_id", "no_revision"],
)
def test_dsh_failures_map_to_explicit_errors(
    monkeypatch, tmp_path, server, fake_kwargs, expected_status, expected_code, expected_reason
) -> None:
    """WP13-B1：DSH 失败/超时映射为明确错误（502/504），**不回退 fixture、不假成功**。"""
    rt, client = build_client(tmp_path)
    fake = FakeDSH(server, client, **fake_kwargs)
    monkeypatch.setattr(dsh_generator_module.run_task, "_execute", fake)
    generator = make_generator(client, tmp_path, fake)
    service = client.app.state.gov.scenarios.service()
    service._generator = generator
    with pytest.raises(GenerationError):
        service.create(
            scenario_key="S2",
            input_data=fixture("s2_demo.json")["input"],
            actor=_clerk_subject(),
        )
    # API 层：按失败类型给明确状态码与错误体（不伪造成功）
    response = client.post(
        "/v1/scenarios/tasks",
        json={"scenario": "S2", "input": fixture("s2_demo.json")["input"]},
        headers={**CLERK, "Idempotency-Key": f"fail-{sorted(fake_kwargs)}"},
    )
    assert response.status_code == expected_status, response.text
    error = response.json()["error"]
    assert error["code"] == expected_code
    assert error["details"]["reason"] == expected_reason
    # 没有任何 revision 被写出来
    tasks = service.list_tasks(_clerk_subject())["items"]
    assert all(int(item.get("current_revision") or 0) == 0 for item in tasks)


def test_dsh_timeout_and_conflict_are_typed_generation_errors() -> None:
    """超时/状态冲突是 `GenerationError` 的子类，且自带 API 映射元数据。"""
    from scenarios.dsh_generator import (
        DSHGenerationError,
        DSHStateConflict,
        DSHTimeout,
    )

    assert issubclass(DSHTimeout, GenerationError)
    assert issubclass(DSHStateConflict, GenerationError)
    assert issubclass(DSHGenerationError, GenerationError)
    assert (DSHTimeout.api_code, DSHTimeout.reason) == ("tool_timeout", "dsh_timeout")
    assert (DSHStateConflict.api_code, DSHStateConflict.reason) == (
        "state_conflict",
        "dsh_state_conflict",
    )
    assert DSHGenerationError.api_code == "upstream_unavailable"


def test_dsh_http_409_maps_to_409_not_500(tmp_path) -> None:
    """生成器对业务 API 的 409（状态冲突）→ `DSHStateConflict` → API 409。"""

    class ConflictClient:
        def request(self, method, path, **kwargs):
            class _Resp:
                status_code = 409
                text = '{"error":{"code":"state_conflict"}}'

                def json(self):
                    return {"error": {"code": "state_conflict", "message": "conflict"}}

            return _Resp()

    generator = DSHGenerator(
        ConflictClient(),
        run_dir=tmp_path / "run",
        dsh_home=tmp_path / "home",
        ensure_home=False,
    )
    from scenarios.dsh_generator import DSHStateConflict

    with pytest.raises(DSHStateConflict):
        generator._task("task-conflict")

    from api.scenarios import _translate

    translated = _translate(DSHStateConflict("conflict"))
    assert translated.code == "state_conflict"
    assert translated.status == 409
    assert translated.details["reason"] == "dsh_state_conflict"


def test_dsh_paths_come_from_env_or_repo(monkeypatch, tmp_path) -> None:
    """WP13-B1：路径从环境变量/仓库相对路径派生，不写死宿主绝对路径。"""
    from scenarios import dsh_generator as module

    home = tmp_path / "custom-home"
    monkeypatch.setenv("GOV_DSH_HOME", str(home))
    monkeypatch.setenv("GOV_DSH_EXE", str(tmp_path / "dsh.exe"))
    monkeypatch.setenv("GOV_DSH_CLI", str(tmp_path / "cli.js"))
    monkeypatch.setenv("GOV_DSH_PYTHON", str(tmp_path / "python.exe"))
    monkeypatch.setenv("GOV_DSH_API_BASE", "http://127.0.0.1:9999")
    try:
        assert module.resolve_dsh_home() == home
        assert module.resolve_dsh_exe() == str(tmp_path / "dsh.exe")
        assert module.resolve_dsh_cli() == str(tmp_path / "cli.js")
        assert module.resolve_python() == str(tmp_path / "python.exe")
        assert module.resolve_api_base() == "http://127.0.0.1:9999"
        generator = DSHGenerator(
            None,  # type: ignore[arg-type] - 只验路径解析，不发起 HTTP
            run_dir=tmp_path / "run",
            ensure_home=False,
        )
        assert generator.dsh_home == home
        assert generator.dsh_exe == str(tmp_path / "dsh.exe")
        assert generator.dsh_cli == str(tmp_path / "cli.js")
        assert generator.python_exe == str(tmp_path / "python.exe")
        assert generator.api_base == "http://127.0.0.1:9999"
    finally:
        monkeypatch.delenv("GOV_DSH_HOME", raising=False)
        monkeypatch.delenv("GOV_DSH_EXE", raising=False)
        monkeypatch.delenv("GOV_DSH_CLI", raising=False)
        monkeypatch.delenv("GOV_DSH_PYTHON", raising=False)
        monkeypatch.delenv("GOV_DSH_API_BASE", raising=False)
    # 默认 home 是仓库相对路径（不依赖宿主机用户名）
    assert module.resolve_dsh_home() == module.ROOT / "dsh" / "dsh-home"


def test_dsh_generator_records_session_binding(monkeypatch, tmp_path, server) -> None:
    """`GenerationResult` 带真实 DSH 会话号/阶段/profile（任务 ↔ 会话绑定）。"""
    rt, client = build_client(tmp_path)
    fake = FakeDSH(server, client)
    monkeypatch.setattr(dsh_generator_module.run_task, "_execute", fake)
    generator = make_generator(client, tmp_path, fake)
    result = generator.generate(
        scenario_key="S2",
        input_data=fixture("s2_demo.json")["input"],
        stage="initial",
        assemble=True,
    )
    assert result.committed is True
    assert result.session_id == "session-test-0001"
    assert result.session_stage == "initial"
    assert result.session_profile == "biz"


def test_relative_dsh_home_is_resolved_before_spawn(monkeypatch, tmp_path) -> None:
    """WP8/e199 回归：`--dsh-home dsh/dsh-home` 相对路径必须解析成绝对路径。

    历史故障（e199 第一次跑）：`run_task` 的子进程 cwd 是 workspace 根，相对
    `DSH_HOME` 被解析到错误的父目录 → DSH 报
    `profile "biz" does not exist`，e2e 在首个会话就 502。
    """
    captured: dict[str, str] = {}

    def fake_execute(command, *, cwd, env, prompt_bytes, timeout_s):
        captured["DSH_HOME"] = env["DSH_HOME"]
        stdout = json.dumps({"type": "session", "sessionId": "session-rel-0001"}) + "\n"
        return stdout.encode("utf-8"), b"", 0, False, "", 0.01

    home_rel = Path("dsh") / "dsh-home"
    (tmp_path / home_rel / "sessions").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run_task, "_execute", fake_execute)
    result = run_task.run(
        "相对 home",
        run_dir=tmp_path / "run",
        task_id="rel-home",
        dsh_home=str(home_rel),
        profile="biz",
    )
    resolved = Path(captured["DSH_HOME"])
    assert resolved.is_absolute(), resolved
    assert resolved == (tmp_path / home_rel).resolve()
    assert Path(result["meta_path"]).is_file()


def test_relative_run_dir_yields_absolute_audit_paths(monkeypatch, tmp_path) -> None:
    """WP9/a2 回归：`--out runs/e2e/...`（相对）时 L1/L2 审计路径必须是绝对路径。

    历史故障（e199）：`DSHGenerator.run_dir` 原样保存相对路径 →
    `GOV_EXEC_AUDIT_PATH` / `GOV_APPROVAL_AUDIT_PATH` 也是相对路径。DSH 子进程的
    cwd 是仓库**父目录**（`run_task.DEFAULT_CWD`），插件 `appendFileSync` 在那里解析
    出不存在的目录 → ENOENT 被插件自己 catch 掉 → `exec-audit.ndjson` /
    `approval-audit.ndjson` 一个都不生成，obs 因此 `kind[approval]=0`。
    """
    monkeypatch.chdir(tmp_path)
    rel = Path("runs") / "e2e" / "rel-audit"
    generator = DSHGenerator(
        None,  # type: ignore[arg-type] - 只验 `_env()`，不发起任何 HTTP
        run_dir=rel,
        dsh_home=tmp_path / "dsh-home",
        ensure_home=False,
    )
    assert generator.run_dir.is_absolute(), generator.run_dir
    assert generator.run_dir == (tmp_path / rel).resolve()

    env = generator._env()
    for key in (
        "GOV_EXEC_AUDIT_PATH",
        "GOV_APPROVAL_AUDIT_PATH",
        "DSH_BIZ_LINKS_PATH",
        "DSH_BIZ_RUN_DIR",
    ):
        assert Path(env[key]).is_absolute(), (key, env[key])
    assert Path(env["GOV_EXEC_AUDIT_PATH"]) == generator.run_dir / "exec-audit.ndjson"
    assert Path(env["GOV_APPROVAL_AUDIT_PATH"]) == generator.run_dir / "approval-audit.ndjson"


def test_timeout_marks_timed_out_and_separates_elapsed(monkeypatch, tmp_path) -> None:
    def fake_execute(command, *, cwd, env, prompt_bytes, timeout_s):
        return b'{"type":"session","sessionId":"session-timeout"}\n', b"slow", -1, True, "", 0.5

    monkeypatch.setattr(run_task, "_execute", fake_execute)
    result = run_task.run(
        "测试超时",
        run_dir=tmp_path / "run",
        task_id="timeout-case",
        timeout_s=0.1,
        dsh_home=tmp_path / "home",
        profile="biz",
    )
    assert result["timed_out"] is True
    assert result["session_path"] is None
    meta = json.loads(Path(result["meta_path"]).read_text(encoding="utf-8"))
    assert meta["timed_out"] is True
    assert meta["session_locate_error"]


# ---------------------------------------------------------------------------
# 6：session 定位失败 / 定位成功
# ---------------------------------------------------------------------------
def test_session_locate_failure_keeps_session_path_none(monkeypatch, tmp_path) -> None:
    def fake_execute(command, *, cwd, env, prompt_bytes, timeout_s):
        stdout = json.dumps(
            {"type": "session", "sessionId": "session-ghost-0001"}
        ) + "\n"
        return stdout.encode("utf-8"), b"", 0, False, "", 0.01

    (tmp_path / "home" / "sessions").mkdir(parents=True)
    monkeypatch.setattr(run_task, "_execute", fake_execute)
    result = run_task.run(
        "定位失败",
        run_dir=tmp_path / "run",
        task_id="ghost",
        dsh_home=tmp_path / "home",
        profile="biz",
    )
    assert result["session_path"] is None
    assert result["session_locate_error"]
    meta = json.loads((tmp_path / "run" / "dsh" / "ghost" / "meta.json").read_text(encoding="utf-8"))
    assert meta["session_path"] is None
    assert "session.v4.jsonl" in meta["session_locate_error"]
    assert Path(result["events_path"]).is_file()
    assert Path(result["prompt_path"]).read_text(encoding="utf-8") == "定位失败"


def test_run_task_locates_and_copies_session(monkeypatch, tmp_path) -> None:
    workspace = tmp_path / "home" / "sessions" / "ws-x" / "session-ok-0001"
    workspace.mkdir(parents=True)
    (workspace / "session.v4.jsonl").write_text('{"type":"session","seq":1}\n', encoding="utf-8")

    def fake_execute(command, *, cwd, env, prompt_bytes, timeout_s):
        stdout = (
            json.dumps({"type": "session", "sessionId": "session-ok-0001"}) + "\n"
            + json.dumps({"type": "tool_call", "callId": "c1", "tool": "x", "input": {}}) + "\n"
        )
        return stdout.encode("utf-8"), b"", 0, False, "", 0.01

    monkeypatch.setattr(run_task, "_execute", fake_execute)
    result = run_task.run(
        "定位成功",
        run_dir=tmp_path / "run",
        task_id="ok",
        dsh_home=tmp_path / "home",
        profile="biz",
    )
    assert result["session_path"] is not None
    assert Path(result["session_path"]).is_file()
    assert result["session_locate_error"] is None
    assert result["tool_calls"] == 1
    assert result["meta"]["session_id"] == "session-ok-0001"


# ---------------------------------------------------------------------------
# 7：`_dsh` 出现在 prompt 与落盘 meta
# ---------------------------------------------------------------------------
def test_dsh_contract_in_prompt_and_meta(monkeypatch, tmp_path, server) -> None:
    rt, client = build_client(tmp_path)
    fake = FakeDSH(server, client)
    monkeypatch.setattr(dsh_generator_module.run_task, "_execute", fake)
    generator = make_generator(client, tmp_path, fake)
    prompt, rendered = generator.prompt_for(
        scenario_key="S2",
        input_data=fixture("s2_demo.json")["input"],
        stage="initial",
        task_id="task-9999",
        revision=1,
        assemble=False,
        token="tok-abc",
        call_id="task-9999:r1",
    )
    assert '_dsh     = {"session_id": "tok-abc", "call_id": "task-9999:r1"}' in prompt
    assert "mcp__business__biz_draft_write" in prompt
    assert "mcp__business__biz_draft_submit" in prompt
    assert "biz_finalize" in prompt  # 明确写"不存在"
    assert rendered.text in prompt
    assert prompt.index("场景任务与产出要求") < prompt.index("交付方式（优先级最高")

    service = client.app.state.gov.scenarios.service()
    service._generator = generator
    payment = service.create(
        scenario_key="S1",
        input_data=fixture("s1_demo.json")["input"],
        actor=_clerk_subject(),
        assemble=False,
    )
    meta_path = Path(generator.sessions[-1]["meta_path"])
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["_dsh"]["session_id"] == fake.calls[-1]["token"]
    assert meta["_dsh"]["call_id"] == f"{payment['task_id']}:r1"
    assert meta["business_task_id"] == payment["task_id"]
    assert meta["stage"] == "initial"
    assert meta["target_revision"] == 1
    assert meta["assemble"] is False


def test_revise_prompt_requires_task_status_and_revise(monkeypatch, tmp_path, server) -> None:
    rt, client = build_client(tmp_path)
    fake = FakeDSH(server, client)
    monkeypatch.setattr(dsh_generator_module.run_task, "_execute", fake)
    generator = make_generator(client, tmp_path, fake)
    prompt, _ = generator.prompt_for(
        scenario_key="S3",
        input_data=fixture("s3_demo.json")["input"],
        stage="revise",
        task_id="task-0007",
        revision=2,
        assemble=True,
        token="tok-r",
        call_id="task-0007:r2",
        feedback="审核意见（要素缺失）：请补齐待办",
        previous={
            "task_id": "task-0007",
            "content": "上一版正文",
            "output": None,
            "validation": {"ok": False, "issues": []},
        },
    )
    assert "mcp__business__biz_task_status" in prompt
    assert '"new_revision": 2' in prompt
    assert "上一版正文" in prompt
    assert "请补齐待办" in prompt


# ---------------------------------------------------------------------------
# 描述 / 样例 / 参数校验
# ---------------------------------------------------------------------------
def test_describe_and_samples(monkeypatch, tmp_path) -> None:
    _rt, client = build_client(tmp_path)
    generator = DSHGenerator(
        client,
        run_dir=tmp_path / "run",
        api_base="http://127.0.0.1:9",
        dsh_home=tmp_path / "home",
        ensure_home=False,
        dsh_version="0.2.2-test",
    )
    described = generator.describe()
    assert described["kind"] == "dsh"
    assert described["model"] == "dsh/moe-a3b"
    assert described["mock"] is False
    assert described["profile"] == "biz"
    assert described["api_base"] == "http://127.0.0.1:9"
    assert described["dsh_version"] == "0.2.2-test"
    assert len(described["tool_surface"]) == 6
    sample = generator.samples("S2")
    assert sample["scenario"] == "S2"
    assert "sample_output" in sample


def test_generator_rejects_revise_without_task_id(monkeypatch, tmp_path) -> None:
    _rt, client = build_client(tmp_path)
    generator = DSHGenerator(
        client,
        run_dir=tmp_path / "run",
        api_base="http://testserver",
        dsh_home=tmp_path / "home",
        ensure_home=False,
        runner=run_task.run,
        dsh_version="test",
    )
    with pytest.raises(GenerationError) as excinfo:
        generator.generate(
            scenario_key="S2",
            input_data=fixture("s2_demo.json")["input"],
            stage="revise",
            previous={"content": "x"},
        )
    assert "previous['task_id']" in str(excinfo.value)


def test_run_e2e_default_engine_is_dsh(tmp_path, monkeypatch, capsys) -> None:
    """WP13-B1：`--engine` 默认就是 dsh（不显式指定 → 走 dsh 门禁，不再默认 real）。"""
    monkeypatch.setattr(run_e2e, "engine_health", lambda base: False)
    out = tmp_path / "e2e"
    code = run_e2e.main(
        ["--scenario", "all", "--out", str(out), "--run-id", "default-engine"]
    )
    assert code == 2
    err = capsys.readouterr().err
    assert "--engine dsh" in err and "/health" in err
    assert not (out / "default-engine").exists()


def test_run_e2e_real_requires_explicit_dev_flag(tmp_path, monkeypatch, capsys) -> None:
    """`--engine real` 是 dev-only：没有 `--dev-real` 就拒绝，不落到产品路径。"""
    monkeypatch.setattr(run_e2e, "engine_health", lambda base: True)
    out = tmp_path / "e2e"
    code = run_e2e.main(
        ["--engine", "real", "--scenario", "all", "--out", str(out), "--run-id", "real-gate"]
    )
    assert code == 2
    err = capsys.readouterr().err
    assert "dev-only" in err and "--dev-real" in err
    assert not (out / "real-gate").exists()


def test_run_e2e_rejects_non_all_scenario(capsys) -> None:
    code = run_e2e.main(["--engine", "mock", "--scenario", "S1", "--run-id", "never"])
    assert code == 2
    captured = capsys.readouterr()
    assert "--scenario 只支持 all" in captured.err
    assert not (ROOT / "runs" / "e2e" / "never").exists()


def test_run_e2e_dsh_engine_accepts_all(tmp_path, monkeypatch) -> None:
    """`--engine dsh` 进入 dsh 分支；这里只验参数解析与"模型不健康就拒绝"的 fail-closed。"""
    monkeypatch.setattr(run_e2e, "engine_health", lambda base: False)
    out = tmp_path / "e2e"
    code = run_e2e.main(
        ["--engine", "dsh", "--scenario", "all", "--out", str(out), "--run-id", "dsh-unhealthy"]
    )
    assert code == 2
    assert not (out / "dsh-unhealthy").exists()


# ---------------------------------------------------------------------------
# run_task 的解析/落盘小工具
# ---------------------------------------------------------------------------
def test_tool_results_parse_string_and_blocks() -> None:
    events = [
        {"type": "tool_call", "callId": "c1", "tool": "mcp__business__biz_draft_write"},
        {"type": "tool_result", "callId": "c1", "status": "completed", "result": '{"ok": true, "task_id": "task-1"}'},
        {"type": "tool_call", "callId": "c2", "tool": "mcp__business__biz_revision_revise"},
        {
            "type": "tool_result",
            "callId": "c2",
            "status": "completed",
            "result": [{"type": "text", "text": '{"ok": true, "task_id": "task-2", "revision": 2}'}],
        },
    ]
    rows = tool_results(events)
    assert [row["payload"]["task_id"] for row in rows] == ["task-1", "task-2"]
    assert dsh_generator_module.find_task_id(rows) == "task-2"
    assert dsh_generator_module.find_task_id(rows[:1]) == "task-1"


def test_run_task_command_and_env_shape() -> None:
    command = run_task.build_command(
        exe="C:/dsh/DeepSeek Harness.exe",
        cli="C:/dsh/app.asar/cli.js",
        profile="biz",
    )
    assert command[1] == "--expose-internals"
    assert command[3] == "--profile" and command[4] == "biz"
    assert "--json" in command
    assert command[command.index("--permission-mode") + 1] == "workspace-write"
    assert command[command.index("--approval-policy") + 1] == "ask"
    env = run_task.build_env(dsh_home=Path("C:/home"), extra_env={"X": "1", "Y": None})
    assert env["DSH_HOME"].endswith("home")
    assert env["ELECTRON_RUN_AS_NODE"] == "1"
    assert env["MOE_A3B_API_KEY"] == "local-vllm-none"
    assert env["X"] == "1" and "Y" not in env


def test_parse_events_counts_lines() -> None:
    text = '{"type":"a"}\nnot-json\n\n{"type":"b"}'
    events, lines = run_task.parse_events(text)
    assert [event["type"] for event in events] == ["a", "b"]
    assert lines == 3
    assert run_task.count_tool_calls(
        [{"type": "tool_call"}, {"type": "text"}, {"type": "tool_call"}]
    ) == 2


# ---------------------------------------------------------------------------
# setup_home：幂等 + DSH 侧策略前缀映射
# ---------------------------------------------------------------------------
def test_setup_home_is_idempotent_and_derives_policy(tmp_path) -> None:
    home = tmp_path / "dsh-home"
    first = setup_home_module.setup(home)
    assert first["ok"] is True
    profile = home / "profiles" / "biz"
    assert (profile / "cordis.yml").is_file()
    assert (profile / "package.json").is_file()
    assert (profile / "cordis.patch.yml").read_bytes() == (
        ROOT / "dsh" / "profile" / "cordis.patch.yml"
    ).read_bytes()
    for short in ("pre-execute", "approval", "shared"):
        assert (profile / "node_modules" / "@gov" / short / "package.json").is_file()
    derived = json.loads((ROOT / "dsh" / "policy.dsh.rules.json").read_text(encoding="utf-8"))
    tools = set(derived["tools"])
    assert "mcp__business__biz_draft_write" in tools
    assert "mcp__business__biz_revision_revise" in tools
    rule_tools = {rule["tool"] for rule in derived["rules"]}
    assert "mcp__business__biz_draft_submit" in rule_tools
    source = json.loads((ROOT / "policy" / "policy.rules.json").read_text(encoding="utf-8"))
    assert derived["policy_fingerprint"] != source["policy_fingerprint"]
    assert derived["derived_from"]["policy_fingerprint"] == source["policy_fingerprint"]

    second = setup_home_module.setup(home)
    assert second["ok"] is True
    assert all(action.startswith("unchanged") for action in second["actions"]), second["actions"]
    assert setup_home_module.setup(home, check=True)["ok"] is True


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _clerk_subject():
    from api.auth import subject_from_mapping

    return subject_from_mapping(KEYS["clerk-key"])


def _reviewer_subject():
    from api.auth import subject_from_mapping

    return subject_from_mapping(KEYS["reviewer-key"])
