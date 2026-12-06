#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Minimal MCP stdio server used by the T4 spike to answer Q3.

It records, at process start and on every tools/call:
  * argv / cwd / pid / ppid
  * the complete environment it received
  * whether any DSH_* variable survived, and whether the probe-injected
    PROBE_TENANT / PROBE_USER values arrived

Dumps go to `<PROBE_DUMP>.<pid>.json` (one file per spawned process; the DSH
MCP client starts a probe process before the serving process) and are appended
to `<PROBE_DUMP>.ndjson`.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


def _dump(kind: str, extra: dict | None = None) -> None:
    base = os.environ.get("PROBE_DUMP")
    if not base:
        return
    env = {k: v for k, v in os.environ.items()}
    record = {
        "kind": kind,
        "ts": time.time(),
        "pid": os.getpid(),
        "ppid": os.getppid(),
        "argv": sys.argv,
        "cwd": os.getcwd(),
        "exe": sys.executable,
        "env": env,
        "dsh_env_keys": sorted(k for k in env if k.startswith("DSH_")),
        "probe_tenant": env.get("PROBE_TENANT"),
        "probe_user": env.get("PROBE_USER"),
        "has_moe_key": "MOE_A3B_API_KEY" in env,
        "secret_like_keys": sorted(
            k for k in env if any(t in k.upper() for t in ("KEY", "PASSWORD", "SECRET", "TOKEN"))
        ),
    }
    if extra:
        record.update(extra)
    try:
        path = Path(f"{base}.{os.getpid()}.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        with open(f"{base}.ndjson", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        pass


TOOLS = [
    {
        "name": "whoami",
        "description": "Return the environment this MCP server process received.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    }
]


def _reply(msg_id, result=None, error=None) -> None:
    payload = {"jsonrpc": "2.0", "id": msg_id}
    if error is not None:
        payload["error"] = error
    else:
        payload["result"] = result
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> int:
    _dump("startup")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = msg.get("method")
        msg_id = msg.get("id")
        params = msg.get("params") or {}
        if method is None:
            continue
        if method == "initialize":
            _dump("initialize", {"protocolVersion": params.get("protocolVersion")})
            _reply(
                msg_id,
                {
                    "protocolVersion": params.get("protocolVersion") or "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "envprobe", "version": "0.0.1"},
                },
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            _reply(msg_id, {"tools": TOOLS})
        elif method == "tools/call":
            name = params.get("name")
            _dump("tools/call", {"tool": name, "arguments": params.get("arguments")})
            text = json.dumps(
                {
                    "pid": os.getpid(),
                    "cwd": os.getcwd(),
                    "dsh_env_keys": sorted(k for k in os.environ if k.startswith("DSH_")),
                    "probe_tenant": os.environ.get("PROBE_TENANT"),
                    "probe_user": os.environ.get("PROBE_USER"),
                },
                ensure_ascii=False,
            )
            _reply(msg_id, {"content": [{"type": "text", "text": text}]})
        elif method == "ping":
            _reply(msg_id, {})
        elif method in ("resources/list", "resources/templates/list"):
            _reply(msg_id, {"resources": [], "resourceTemplates": []})
        elif method == "prompts/list":
            _reply(msg_id, {"prompts": []})
        else:
            if msg_id is not None:
                _reply(msg_id, error={"code": -32601, "message": f"method not found: {method}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
