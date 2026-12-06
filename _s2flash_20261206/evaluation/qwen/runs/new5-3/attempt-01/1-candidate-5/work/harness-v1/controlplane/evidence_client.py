"""Evidence driver: talk to ``lab_gateway_server`` over real MCP stdio.

    python controlplane/evidence_client.py --state-dir controlplane/evidence/run1

It exercises the control plane exactly the way DSH does (MCP calls, no model):
 1. list tools (12 names must match the lab server);
 2. start_batch -> read -> extract -> validate;
 3. write_result twice with identical arguments -> second must be dedup_hit;
 4. print journal / audit / trajectory evidence files.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parent
SERVER = HERE / "lab_gateway_server.py"


def _payload(result) -> dict:
    """Unwrap an MCP CallToolResult into plain Python."""
    content = getattr(result, "content", None) or []
    for item in content:
        text = getattr(item, "text", None)
        if text:
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return {"raw": text}
    return {"raw": str(result)}


async def run(state_dir: Path, *, crash: bool = False) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    state_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["GOV_CTRL_STATE_DIR"] = str(state_dir)
    env["GOV_CTRL_TASK_ID"] = "dsh-evidence"
    env["LAB_STATE_PATH"] = str(state_dir / "lab_state.json")
    env["LAB_LOG_PATH"] = str(state_dir / "lab_tool_calls.jsonl")
    if crash:
        env["GOV_CTRL_CRASH_ONCE"] = "1"

    params = StdioServerParameters(
        command=sys.executable,
        args=[str(SERVER)],
        env=env,
        cwd=str(HARNESS),
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = sorted(t.name for t in tools.tools)
            print("TOOLS", len(names), names)

            async def call(name: str, **args):
                out = _payload(await session.call_tool(name, args))
                print(f"CALL {name} {json.dumps(args, ensure_ascii=False)[:120]}")
                print("  ->", json.dumps(out, ensure_ascii=False)[:360])
                return out

            await call("start_batch", batch_id="evidence-1")
            doc = "01_standard_cn.txt"
            await call("read_doc", doc_id=doc)
            fields = await call("extract_fields", doc_id=doc)
            await call("validate_fields", doc_id=doc, fields=fields)
            first = await call("write_result", doc_id=doc, fields=fields)
            second = await call("write_result", doc_id=doc, fields=fields)
            print("DEDUP", json.dumps(
                {
                    "first_hit": first.get("dedup_hit"),
                    "second_hit": second.get("dedup_hit"),
                    "same_receipt": first.get("receipt") == second.get("receipt"),
                    "first_journal_seq": first.get("journal_seq"),
                    "second_journal_seq": second.get("journal_seq"),
                },
                ensure_ascii=False,
            ))
            try:
                await call("finish", status="complete")
            except Exception as exc:  # finish may be gated by the lab chain
                print("FINISH_ERROR", type(exc).__name__, str(exc)[:160])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state-dir", default=str(HERE / "evidence" / "run1"))
    ap.add_argument("--crash", action="store_true")
    ns = ap.parse_args(argv)
    asyncio.run(run(Path(ns.state_dir).expanduser().resolve(), crash=ns.crash))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

