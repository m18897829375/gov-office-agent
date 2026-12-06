#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""观测树：把 DSH `--json` 事件流（+ 可选审计 / session）拼成 session → turn → step → tool 树。

数据源与口径（必须与报告一致）：
- **DSH `--json` 事件不带时间戳**（T4/E136 实测），所以单靠 events 无法算耗时。
- **session JSONL 带 `seq/time`**（`tool/call` 与 `tool/result` 各有），因此提供
  `--session` 时可按 `callId` 回填 `ts_start/ts_end/duration_ms`，并给出工具耗时 p50/p95。
- 不给 `--session` 时保持 `timestamps_available=False`、`duration_ms=None`，
  CLI 会明确打印"未提供 session，无耗时"。
- **时间戳错序**（`result.time < call.time`）不静默取绝对值，而是标记
  `invalid_duration=true` 并计入 `invalid_durations`，duration 置 None。
- **join 键是 `callId`**：events、审计、session 三者都按它对齐；审计缺失时 `audit_joined=False`。
- **trajectory 不 join**：`TrajectoryRecord` 无 `callId`（04 §3.4），间接关联易误配。

用法：
    python obs/trace_tree.py --events <events.jsonl> [--audit <audit.ndjson>]
        [--session <session.v4.jsonl>] --out <dir>
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping


class TraceTreeError(RuntimeError):
    """输入不可用（文件缺失 / 整体不是 NDJSON）时抛出，由调用方 fail-closed。"""


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _content_digest(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def _read_ndjson(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        raise TraceTreeError(f"file not found: {p}")
    rows: list[dict[str, Any]] = []
    for lineno, raw in enumerate(p.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise TraceTreeError(f"{p.name}:{lineno}: invalid json: {exc}") from exc
        if isinstance(obj, dict):
            rows.append(obj)
    if not rows:
        raise TraceTreeError(f"empty ndjson: {p}")
    return rows


def _load_audit(path: str | Path) -> dict[str, dict[str, Any]]:
    """按 call_id 建索引。`plugin-mounted` 等非调用行忽略。"""
    index: dict[str, dict[str, Any]] = {}
    for row in _read_ndjson(path):
        call_id = row.get("call_id")
        if not call_id:
            continue
        index[str(call_id)] = {
            "ts": row.get("ts"),
            "verdict": row.get("verdict"),
            "enforcement": row.get("enforcement"),
            "rule": row.get("rule"),
            "code": row.get("code"),
            "exec_layer": row.get("exec_layer"),
            "reason": row.get("reason"),
            "args_digest": row.get("args_digest"),
            "tripped": row.get("tripped"),
        }
    return index


def _load_session_times(path: str | Path) -> dict[str, dict[str, int | None]]:
    """从 DSH session v4 JSONL 抽 `callId → {start_ms, end_ms}`（epoch ms）。"""
    times: dict[str, dict[str, int | None]] = {}
    for row in _read_ndjson(path):
        rtype = row.get("type")
        data = row.get("data") or {}
        ts = row.get("time")
        if rtype == "tool/call":
            call_id = str(data.get("callId") or "")
            if call_id:
                times.setdefault(call_id, {"start_ms": None, "end_ms": None})["start_ms"] = ts
        elif rtype == "tool/result":
            message = data.get("message") or {}
            call_id = str(message.get("toolCallId") or data.get("callId") or "")
            if call_id:
                times.setdefault(call_id, {"start_ms": None, "end_ms": None})["end_ms"] = ts
    return times


def _percentile(values: Iterable[float], q: float) -> float | None:
    """nearest-rank 分位（与 eval 口径一致：ceil(q*n)-1）。"""
    vals = sorted(float(v) for v in values)
    if not vals:
        return None
    if not (0.0 < q <= 1.0):
        raise TraceTreeError(f"percentile q out of range: {q}")
    idx = max(0, min(len(vals) - 1, math.ceil(q * len(vals)) - 1))
    return round(vals[idx], 3)


# ---------------------------------------------------------------------------
# 建树
# ---------------------------------------------------------------------------


def _new_turn(turn: int) -> dict[str, Any]:
    return {"turn": turn, "steps": []}


def _new_step(turn: int, step: int) -> dict[str, Any]:
    return {"turn": turn, "step": step, "tools": [], "texts": []}


def _ensure_turn(turns: list[dict[str, Any]], turn_no: int) -> dict[str, Any]:
    for t in turns:
        if t["turn"] == turn_no:
            return t
    t = _new_turn(turn_no)
    turns.append(t)
    return t


def _ensure_step(turn: dict[str, Any], step_no: int) -> dict[str, Any]:
    for s in turn["steps"]:
        if s["step"] == step_no:
            return s
    s = _new_step(turn["turn"], step_no)
    turn["steps"].append(s)
    return s


def _find_tool_node(turns: list[dict[str, Any]], call_id: str) -> dict[str, Any] | None:
    for t in turns:
        for s in t["steps"]:
            for node in s["tools"]:
                if node["call_id"] == call_id:
                    return node
    return None


def build_tree(
    events_path: str | Path,
    audit_path: str | Path | None = None,
    session_path: str | Path | None = None,
) -> dict[str, Any]:
    """把事件流拼成树；返回可直接 JSON 序列化的 dict。

    校验：树内 tool 节点数必须等于事件流中 `tool_call` 数，否则 `mismatch` 非空。
    提供 `session_path` 时按 callId 回填耗时并给出 p50/p95。
    """
    events = _read_ndjson(events_path)
    audit = _load_audit(audit_path) if audit_path else {}

    session_id: str | None = None
    cwd: str | None = None
    turns: list[dict[str, Any]] = []
    final: dict[str, Any] | None = None
    counts = {"tool_call": 0, "tool_result": 0, "status": 0, "text": 0, "other": 0}
    current_turn = 1
    current_step = 1

    for ev in events:
        etype = ev.get("type")
        if etype == "session":
            session_id = ev.get("sessionId") or session_id
            cwd = ev.get("cwd") or cwd
        elif etype == "status":
            counts["status"] += 1
            phase = ev.get("phase")
            if ev.get("turn") is not None:
                current_turn = int(ev["turn"])
            if ev.get("step") is not None:
                current_step = int(ev["step"])
            if phase == "turn_start":
                _ensure_turn(turns, current_turn)
            elif phase == "step_start":
                _ensure_step(_ensure_turn(turns, current_turn), current_step)
        elif etype == "tool_call":
            counts["tool_call"] += 1
            call_id = str(ev.get("callId") or "")
            step = _ensure_step(_ensure_turn(turns, current_turn), current_step)
            node = {
                "call_id": call_id,
                "tool": ev.get("tool"),
                "input_digest": _content_digest(ev.get("input") or {}),
                "status": None,
                "error": None,
                "result_preview": None,
                "ts_start": None,
                "ts_end": None,
                "duration_ms": None,
                "invalid_duration": False,
                "audit": audit.get(call_id),
            }
            step["tools"].append(node)
        elif etype == "tool_result":
            counts["tool_result"] += 1
            call_id = str(ev.get("callId") or "")
            node = _find_tool_node(turns, call_id)
            if node is None:
                # 结果先于调用出现（或调用事件缺失）：补一个孤儿节点并计入 mismatch
                step = _ensure_step(_ensure_turn(turns, current_turn), current_step)
                node = {
                    "call_id": call_id,
                    "tool": None,
                    "input_digest": None,
                    "status": None,
                    "error": None,
                    "result_preview": None,
                    "ts_start": None,
                    "ts_end": None,
                    "duration_ms": None,
                    "invalid_duration": False,
                    "audit": audit.get(call_id),
                    "orphan": True,
                }
                step["tools"].append(node)
            node["status"] = ev.get("status")
            res = ev.get("result")
            node["result_preview"] = (str(res)[:200] if res is not None else None)
            if ev.get("status") not in (None, "completed"):
                node["error"] = str(res)[:200] if res is not None else str(ev.get("status"))
        elif etype == "text":
            counts["text"] += 1
            if turns and turns[-1]["steps"]:
                turns[-1]["steps"][-1]["texts"].append(ev.get("text"))
        elif etype == "final":
            final = {"reason": ev.get("reason"), "text": ev.get("text")}
        else:
            counts["other"] += 1

    tool_nodes = [node for t in turns for s in t["steps"] for node in s["tools"]]
    mismatch: list[str] = []
    if len(tool_nodes) != counts["tool_call"]:
        mismatch.append(f"tool_nodes={len(tool_nodes)} != tool_call_events={counts['tool_call']}")
    if counts["tool_call"] != counts["tool_result"]:
        mismatch.append(f"tool_call={counts['tool_call']} != tool_result={counts['tool_result']}")
    orphans = [n["call_id"] for n in tool_nodes if n.get("orphan")]
    if orphans:
        mismatch.append(f"orphan_results={orphans}")

    # 可选：按 callId 回填 session 时间戳并计算耗时
    durations: list[float] = []
    invalid_durations: list[str] = []
    session_times_missing = 0
    if session_path:
        times = _load_session_times(session_path)
        for node in tool_nodes:
            entry = times.get(node["call_id"])
            if entry is None:
                if node["call_id"]:
                    session_times_missing += 1
                continue
            start, end = entry.get("start_ms"), entry.get("end_ms")
            node["ts_start"] = start
            node["ts_end"] = end
            if start is None or end is None:
                continue
            delta = int(end) - int(start)
            if delta < 0:
                node["invalid_duration"] = True
                node["duration_ms"] = None
                invalid_durations.append(node["call_id"])
                continue
            node["duration_ms"] = delta
            durations.append(float(delta))

    tools_joined = [n for n in tool_nodes if n.get("audit")]
    return {
        "session_id": session_id,
        "cwd": cwd,
        "turns": turns,
        "final": final,
        "counts": counts,
        "tool_nodes": len(tool_nodes),
        "audit_joined": bool(audit) and bool(tools_joined),
        "audit_joined_count": len(tools_joined),
        "session_joined": bool(session_path) and any(n.get("ts_start") is not None for n in tool_nodes),
        "session_times_missing": session_times_missing,
        "timestamps_available": bool(durations),
        "durations_ms": durations,
        "duration_p50_ms": _percentile(durations, 0.50),
        "duration_p95_ms": _percentile(durations, 0.95),
        "invalid_durations": invalid_durations,
        "trajectory_joined": False,  # TrajectoryRecord 无 callId，本树不 join（见模块 docstring）
        "mismatch": mismatch,
        "source": {
            "events": str(events_path),
            "audit": str(audit_path) if audit_path else None,
            "session": str(session_path) if session_path else None,
        },
    }


def summarize(tree: Mapping[str, Any]) -> dict[str, Any]:
    tools = [n for t in tree["turns"] for s in t["steps"] for n in s["tools"]]
    by_verdict: dict[str, int] = {}
    errors = 0
    for node in tools:
        a = node.get("audit") or {}
        v = a.get("verdict") or "unknown"
        by_verdict[v] = by_verdict.get(v, 0) + 1
        if node.get("error"):
            errors += 1
    return {
        "session_id": tree["session_id"],
        "turns": len(tree["turns"]),
        "steps": sum(len(t["steps"]) for t in tree["turns"]),
        "tools": len(tools),
        "by_verdict": by_verdict,
        "tool_errors": errors,
        "audit_joined": tree["audit_joined"],
        "audit_joined_count": tree["audit_joined_count"],
        "session_joined": tree.get("session_joined", False),
        "session_times_missing": tree.get("session_times_missing", 0),
        "timestamps_available": tree["timestamps_available"],
        "duration_p50_ms": tree.get("duration_p50_ms"),
        "duration_p95_ms": tree.get("duration_p95_ms"),
        "invalid_durations": tree.get("invalid_durations", []),
        "trajectory_joined": tree["trajectory_joined"],
        "mismatch": tree["mismatch"],
    }


def render_markdown(tree: Mapping[str, Any]) -> str:
    s = summarize(tree)
    p50 = s["duration_p50_ms"]
    p95 = s["duration_p95_ms"]
    dur_txt = f"{p50} / {p95} ms" if p50 is not None else "n/a（未提供 session 或时间戳不足）"
    lines = [
        f"# 观测树：`{s['session_id']}`",
        "",
        f"- turn / step / tool：**{s['turns']} / {s['steps']} / {s['tools']}**",
        f"- 审计 join：`{s['audit_joined']}`（{s['audit_joined_count']}/{s['tools']} 个调用匹配到 callId）",
        f"- session join：`{s['session_joined']}`（缺失 {s['session_times_missing']} 个 callId）",
        f"- 时间戳可得：`{s['timestamps_available']}`",
        f"- 工具耗时 p50 / p95：**{dur_txt}**",
        f"- 非法耗时（result<call）：`{s['invalid_durations']}`",
        f"- 规则：`{json.dumps(s['mismatch'], ensure_ascii=False)}`",
        "",
    ]
    for t in tree["turns"]:
        lines.append(f"## turn {t['turn']}")
        for st in t["steps"]:
            lines.append(f"### step {st['step']}")
            for node in st["tools"]:
                a = node.get("audit") or {}
                verdict = a.get("verdict", "-")
                rule = a.get("rule", "-")
                status = node.get("status", "-")
                status_txt = status if status is not None else "pending"
                duration = node.get("duration_ms")
                dur_part = f" · {duration} ms" if duration is not None else ""
                if node.get("invalid_duration"):
                    dur_part = " · invalid_duration"
                lines.append(
                    f"- `{node['tool']}` · {node['call_id']} · {status_txt} · verdict={verdict} · rule={rule}{dur_part}"
                )
                if node.get("error"):
                    lines.append(f"  - error: {node['error']}")
            for text in st["texts"]:
                if text:
                    lines.append(f"- text: {str(text)[:160]}")
    if tree.get("final"):
        lines.append("")
        lines.append(f"## final（{tree['final'].get('reason')}）")
        lines.append("")
        lines.append(str(tree["final"].get("text") or "")[:2000])
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="DSH 事件流观测树（可 join 审计与 session 耗时）")
    ap.add_argument("--events", required=True, help="DSH --json NDJSON")
    ap.add_argument("--audit", default="", help="可选：M1 审计 JSONL（按 callId join）")
    ap.add_argument(
        "--session",
        default="",
        help="可选：DSH session v4 JSONL（按 callId 回填 ts_start/ts_end/duration_ms）",
    )
    ap.add_argument("--out", required=True, help="输出目录")
    args = ap.parse_args(argv)

    try:
        tree = build_tree(args.events, args.audit or None, args.session or None)
    except TraceTreeError as exc:
        print(f"[trace_tree] ERROR: {exc}", file=sys.stderr)
        return 1

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "trace.json").write_text(json.dumps(tree, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "trace.md").write_text(render_markdown(tree), encoding="utf-8")
    s = summarize(tree)
    print(
        f"[trace_tree] turns={s['turns']} steps={s['steps']} tools={s['tools']} "
        f"audit_joined={s['audit_joined']}({s['audit_joined_count']}) "
        f"session_joined={s['session_joined']} timestamps={s['timestamps_available']} "
        f"p50={s['duration_p50_ms']} p95={s['duration_p95_ms']}"
    )
    if not args.session:
        print("[trace_tree] 未提供 session，无耗时（duration_ms=null）")
    if s["invalid_durations"]:
        print(f"[trace_tree] INVALID DURATIONS: {s['invalid_durations']}", file=sys.stderr)
    if s["mismatch"]:
        print(f"[trace_tree] MISMATCH: {s['mismatch']}", file=sys.stderr)
        return 2
    print(f"[trace_tree] out: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
