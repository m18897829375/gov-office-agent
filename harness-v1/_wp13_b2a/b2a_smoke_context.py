"""WP13-B2A 冒烟：证明 biz（office 岗位）会话的**模型上下文**里有业务契约与岗位技能。

只做一件事：用 `dsh/run_task.py` 起一次 headless 会话（隔离 home / profile `biz`），
任务书要求模型 (1) 用 `skill` 工具加载 `s2-doc-draft`，(2) 用一行话复述它看到的
“工作区指令（AGENTS.md）第一条”和“技能第一条硬规矩”。不写产物、不碰业务 API。

证据（本次运行目录）：
    <run_dir>/dsh/<label>/{prompt.txt,events.jsonl,stderr.log,meta.json,session.v4.jsonl}
    <run_dir>/context-evidence.json   # 从 session.v4.jsonl 抽出的上下文证据摘要

口径：
- `skills_catalog` = 会话日志里出现过的 `<available_skills>` 块（技能目录进了上下文）；
- `agent_instructions` = 出现过的 `Instructions from:` 基线（AGENTS.md 进了上下文）；
- `request_tools` = 最后一次 `request/header` 里模型看到的工具名列表（含 `skill`）；
- `skill_tool_calls` = 模型真的调过 `skill` 的次数与技能名（按 tool_call 事件）。

用法：
    python _wp13_b2a/b2a_smoke_context.py --run-dir runs/e2e/b2a-20261201/b2a-smoke-01
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (ROOT, ROOT / "src"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from dsh import run_task  # noqa: E402

POLICY = ROOT / "dsh" / "policy.dsh.rules.json"
API_BASE = "http://127.0.0.1:6017"
PROMPT = """# 冒烟会话：证明这个岗位的上下文里有业务契约与技能

这是一次**能力冒烟**，不是业务任务：不要写任何产物、不要调用业务写工具、不要创建任务。

请依次做两件事：

1. 调用 `skill` 工具，加载技能 `s2-doc-draft`（名字逐字）。
2. 用**一行中文**回答两点：
   - 你上下文里的工作区指令（AGENTS.md）第一条说业务是做什么的？
   - 技能 `s2-doc-draft` 的第一条硬规矩（关于 AI 能不能定稿）是什么？

只回这一行，不要解释过程、不要复述全文。
"""


def _env(run_dir: Path) -> dict[str, str]:
    """与 `scenarios/dsh_generator.py::_env()` 同口径的 L1/L2 + 业务 MCP 环境。

    少了这一批变量，L1（`gov-pre-execute`）会因为找不到策略而 **fail-closed**，
    每次工具调用都返回 `POLICY_UNAVAILABLE`——冒烟就测不到技能/工具面。
    """
    return {
        "GOV_POLICY_JSON": str(POLICY),
        "GOV_SUBJECT_JSON": json.dumps(
            {
                "roles": ["clerk"],
                "clearance": "public",
                "tenant_id": "t1",
                "user_id": "clerk-01",
            },
            ensure_ascii=False,
        ),
        "GOV_EXEC_AUDIT_PATH": str(run_dir / "exec-audit.ndjson"),
        "GOV_MAX_TOOL_CALLS": "50",
        "GOV_MAX_DENIES": "8",
        "GOV_APPROVAL_POLICY_JSON": str(POLICY),
        "GOV_APPROVAL_AUDIT_PATH": str(run_dir / "approval-audit.ndjson"),
        "GOV_APPROVAL_TIMEOUT_MS": "3000",
        "GOV_APPROVAL_MODE": "ask",
        "GOV_DEFER_APPROVAL": "1",
        "DSH_BIZ_API_BASE": API_BASE,
        "DSH_BIZ_API_KEY": "clerk-key",
        "DSH_BIZ_RUN_DIR": str(run_dir / "business-mcp"),
        "DSH_BIZ_LINKS_PATH": str(run_dir / "mcp-links.ndjson"),
        "DSH_BIZ_TASK_TIMEOUT_MS": "60000",
    }


def _load_session(path: Path) -> list[dict]:
    events: list[dict] = []
    if not path.is_file():
        return events
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
    return events


def _iter_strings(node: object):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _iter_strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _iter_strings(value)


def _collect_tools(node: object, out: list[str]) -> None:
    if isinstance(node, dict):
        tools = node.get("tools")
        if isinstance(tools, list):
            for item in tools:
                if isinstance(item, dict) and item.get("name"):
                    out.append(str(item["name"]))
        for value in node.values():
            _collect_tools(value, out)
    elif isinstance(node, list):
        for value in node:
            _collect_tools(value, out)


def _flatten_content(message: object) -> str:
    if not isinstance(message, dict):
        return ""
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(item.get("text") or "") for item in content if isinstance(item, dict)
        )
    return ""


def context_evidence(session_events: list[dict], dsh_events: list[dict]) -> dict:
    blobs = list(_iter_strings(session_events))
    joined = "\n".join(blobs)
    catalog_match = re.search(
        r"<available_skills>([\s\S]{0,4000}?)</available_skills>", joined
    )
    listed = (
        re.findall(r"^- `([a-z0-9-]+)`", catalog_match.group(1), re.MULTILINE)
        if catalog_match
        else []
    )
    instructions = re.findall(r"Instructions from: ([^\r\n]+)", joined)
    system_messages = [
        _flatten_content((event.get("data") or {}).get("message"))
        for event in session_events
        if str(event.get("type")) == "system/message"
    ]
    persona = next((text for text in system_messages if text.strip()), "")

    request_tools: list[str] = []
    for event in session_events:
        if str(event.get("type")) != "request/header":
            continue
        names: list[str] = []
        _collect_tools(event.get("data"), names)
        if names:
            request_tools = names

    skill_calls = [
        {"tool": str(event.get("tool") or ""), "input": event.get("input")}
        for event in dsh_events
        if str(event.get("tool") or "") == "skill"
    ]
    skill_results = [
        {
            "status": event.get("status"),
            "head": str(event.get("result") or "")[:200],
        }
        for event in dsh_events
        if str(event.get("type")) == "tool_result"
        and str(event.get("callId")) in {
            str(call.get("callId")) for call in dsh_events if call.get("type") == "tool_call"
            and str(call.get("tool")) == "skill"
        }
    ]
    final_text = "\n".join(
        str(event.get("text") or "") for event in dsh_events if event.get("type") == "text"
    )
    return {
        "persona_head": persona.strip()[:200],
        "skills_catalog_present": bool(catalog_match),
        "skills_listed": listed,
        "agent_instructions_present": bool(instructions),
        "agent_instructions_sources": instructions,
        "request_tools": request_tools,
        "skill_tool_calls": skill_calls,
        "skill_tool_results": skill_results,
        "final_text": final_text.strip(),
        "session_event_count": len(session_events),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="B2A 上下文冒烟（headless DSH）")
    parser.add_argument(
        "--run-dir",
        default=str(ROOT / "runs" / "e2e" / "b2a-20261201" / "b2a-smoke-01"),
    )
    parser.add_argument("--task-id", default="b2a-smoke-01")
    parser.add_argument("--timeout", type=float, default=240.0)
    args = parser.parse_args(argv)

    run_dir = Path(args.run_dir).resolve()
    result = run_task.run(
        PROMPT,
        run_dir=run_dir,
        task_id=args.task_id,
        timeout_s=args.timeout,
        extra_env=_env(run_dir),
        profile="biz",
    )
    session_events = _load_session(Path(result["session_path"])) if result["session_path"] else []
    evidence = context_evidence(session_events, result["events"])
    evidence.update(
        {
            "exit_code": result["exit_code"],
            "timed_out": result["timed_out"],
            "elapsed_s": result["elapsed_s"],
            "session_id": result["session_id"],
            "session_path": result["session_path"],
            "session_locate_error": result["session_locate_error"],
            "tool_calls": result["tool_calls"],
            "prompt_path": result["prompt_path"],
        }
    )
    out = run_dir / "context-evidence.json"
    out.write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(evidence, ensure_ascii=False, indent=2, sort_keys=True))
    ok = (
        result["exit_code"] == 0
        and not result["timed_out"]
        and evidence["skills_catalog_present"]
        and evidence["agent_instructions_present"]
        and any(name == "skill" for name in evidence["request_tools"])
    )
    print(f"[b2a-smoke] ok={ok} evidence={out}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
