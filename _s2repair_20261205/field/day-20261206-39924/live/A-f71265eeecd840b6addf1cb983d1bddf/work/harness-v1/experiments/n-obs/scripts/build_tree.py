#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T25 Arm A：把 DSH `--json` 事件流拼成 trace 树，并计算"链路完整率"。

span 约定（自研树）：
  session (root)
    └─ turn{turn}
         └─ step{turn, step}
              ├─ tool[callId]  (name, status, input_keys)
              └─ text

完整率 = 有父 step 且带 callId 的 tool span 数 / tool_call 事件数。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def build(events_path: Path) -> dict:
    events = [json.loads(l) for l in events_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    session = None
    spans: list[dict] = []
    turn = None
    step = None
    tools: dict[str, dict] = {}
    tool_calls = 0
    tool_spans_with_parent = 0

    for ev in events:
        t = ev.get("type")
        if t == "session":
            session = ev.get("sessionId")
            spans.append({"id": "session", "parent": None, "kind": "session", "name": session,
                          "session_id": session, "cwd": ev.get("cwd")})
        elif t == "status":
            phase = ev.get("phase")
            if phase == "turn_start":
                turn = ev.get("turn")
                spans.append({"id": f"turn-{turn}", "parent": "session", "kind": "turn", "name": f"turn {turn}",
                              "turn": turn})
            elif phase == "turn_end":
                spans.append({"id": f"turn-{turn}-end", "parent": f"turn-{turn}", "kind": "turn_end",
                              "name": "turn_end", "reason": (ev.get("reason") or {}).get("kind"),
                              "usage": ev.get("usage")})
            elif phase == "step_start":
                step = ev.get("step")
                spans.append({"id": f"step-{turn}-{step}", "parent": f"turn-{turn}", "kind": "step",
                              "name": f"step {step}", "turn": turn, "step": step})
            elif phase == "step_end":
                spans.append({"id": f"step-{turn}-{step}-end", "parent": f"step-{turn}-{step}", "kind": "step_end",
                              "name": "step_end", "usage": ev.get("usage")})
        elif t == "tool_call":
            tool_calls += 1
            cid = ev.get("callId")
            parent = f"step-{turn}-{step}"
            tools[cid] = {"id": f"tool-{cid}", "parent": parent, "kind": "tool", "name": ev.get("tool"),
                          "call_id": cid, "input_keys": sorted((ev.get("input") or {}).keys()),
                          "status": None, "result": None}
            spans.append(tools[cid])
            if parent.startswith("step-") and step is not None:
                tool_spans_with_parent += 1
        elif t == "tool_result":
            cid = ev.get("callId")
            if cid in tools:
                tools[cid]["status"] = ev.get("status")
                tools[cid]["result"] = ev.get("result")
        elif t == "text":
            spans.append({"id": f"text-{len(spans)}", "parent": f"step-{turn}-{step}", "kind": "text",
                          "name": "assistant_text", "length": len(ev.get("text") or "")})
        elif t == "final":
            spans.append({"id": "final", "parent": "session", "kind": "final", "name": "final",
                          "reason": (ev.get("reason") or {}).get("kind")})

    return {
        "session_id": session,
        "span_count": len(spans),
        "tool_calls": tool_calls,
        "tool_spans_with_parent": tool_spans_with_parent,
        "completeness": round(tool_spans_with_parent / tool_calls, 4) if tool_calls else None,
        "spans": spans,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--events", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    tree = build(Path(args.events))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(tree, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in tree.items() if k != "spans"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
