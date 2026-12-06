#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Rollout：录制（包装既有 headless 方式）与离线回放（不调模型）。

诚实边界：
- `record` 需要 GPU（真实模型端点），默认 `--dry-run`，**不静默真跑**；真跑时必须显式
  传 `--execute`，且只允许 `--permission-mode read-only/workspace-write`（禁 danger-full-access）。
- `replay` 只从会话 JSONL 还原轨迹并复算指标，**不产生任何模型调用**。
- 回放记录的 `verdict` 是**结果派生**（completed→allow，否则 deny），不是策略原始裁决，
  报告里必须标 `verdict_source="result_derived"`。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

HARNESS_ROOT = Path(__file__).resolve().parents[1]
EVAL_METRICS = HARNESS_ROOT / "eval" / "trajectory_metrics.py"
DEFAULT_DSH_EXE = Path(
    r"C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\DeepSeek Harness.exe"
)


class RolloutError(RuntimeError):
    """输入/环境不可用。"""


def _read_ndjson(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        raise RolloutError(f"file not found: {p}")
    out: list[dict[str, Any]] = []
    for lineno, raw in enumerate(p.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RolloutError(f"{p.name}:{lineno}: invalid json: {exc}") from exc
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _digest(obj: Any) -> str:
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load_metrics_module():
    if not EVAL_METRICS.is_file():
        raise RolloutError(f"eval metrics not found: {EVAL_METRICS}")
    spec = importlib.util.spec_from_file_location("eval_trajectory_metrics_replay", EVAL_METRICS)
    if spec is None or spec.loader is None:
        raise RolloutError("cannot load eval/trajectory_metrics.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# record（包装既有 headless 方式，默认 dry-run）
# ---------------------------------------------------------------------------


def build_record_command(
    task_file: str | Path,
    out_dir: str | Path,
    *,
    dsh_exe: str | Path | None = None,
    dsh_home: str | Path | None = None,
    profile: str = "m2-closed",
    permission_mode: str = "read-only",
    approval_policy: str = "ask",
    timeout_s: int = 120,
) -> dict[str, Any]:
    """构造录制命令（不执行）。`danger-full-access` 一律拒绝。"""
    task = Path(task_file)
    if not task.is_file():
        raise RolloutError(f"task file not found: {task}")
    if permission_mode == "danger-full-access":
        raise RolloutError("refuse danger-full-access for rollout recording")
    exe = Path(dsh_exe) if dsh_exe else DEFAULT_DSH_EXE
    out = Path(out_dir)
    home = Path(dsh_home) if dsh_home else out / "dsh-home"
    cmd = [
        str(exe),
        "--profile",
        profile,
        "--json",
        "--permission-mode",
        permission_mode,
        "--approval-policy",
        approval_policy,
    ]
    env = {
        "DSH_HOME": str(home),
        "GOV_ROLLOUT_OUT": str(out),
        "ELECTRON_RUN_AS_NODE": "1",
    }
    return {
        "cmd": cmd,
        "env": env,
        "stdin": task.read_text(encoding="utf-8-sig"),
        "timeout_s": timeout_s,
        "requires_gpu": True,
        "dsh_exe": str(exe),
        "dsh_home": str(home),
        "out_dir": str(out),
    }


def record(
    task_file: str | Path,
    out_dir: str | Path,
    *,
    execute: bool = False,
    dsh_exe: str | Path | None = None,
    profile: str = "m2-closed",
    permission_mode: str = "read-only",
    approval_policy: str = "ask",
    timeout_s: int = 120,
) -> dict[str, Any]:
    """录制一次 headless 运行。`execute=False` 时只返回计划（dry-run）。"""
    plan = build_record_command(
        task_file,
        out_dir,
        dsh_exe=dsh_exe,
        profile=profile,
        permission_mode=permission_mode,
        approval_policy=approval_policy,
        timeout_s=timeout_s,
    )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    meta = {
        "kind": "rollout_record",
        "requires_gpu": True,
        "executed": bool(execute),
        "cmd": plan["cmd"],
        "dsh_home": plan["dsh_home"],
        "permission_mode": permission_mode,
        "approval_policy": approval_policy,
        "task_file": str(task_file),
    }
    if not execute:
        (out / "record-plan.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"executed": False, "plan": meta}

    env = dict(os.environ)
    env.update(plan["env"])
    started = __import__("time").time()
    try:
        proc = subprocess.run(
            plan["cmd"],
            input=plan["stdin"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            timeout=plan["timeout_s"],
        )
    except subprocess.TimeoutExpired as exc:
        meta["timed_out"] = True
        meta["elapsed_s"] = round(__import__("time").time() - started, 3)
        (out / "events.jsonl").write_text(exc.stdout or "", encoding="utf-8")
        (out / "record-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        raise RolloutError(f"rollout timed out after {plan['timeout_s']}s") from exc
    elapsed = round(__import__("time").time() - started, 3)
    (out / "events.jsonl").write_text(proc.stdout or "", encoding="utf-8")
    (out / "stderr.log").write_text(proc.stderr or "", encoding="utf-8")
    meta.update({"timed_out": False, "exit_code": proc.returncode, "elapsed_s": elapsed})
    (out / "record-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"executed": True, "meta": meta}


# ---------------------------------------------------------------------------
# replay（离线，不调模型）
# ---------------------------------------------------------------------------


def _text_of(message: Mapping[str, Any]) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
        return "".join(parts)
    return ""


def session_to_records(session_path: str | Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """DSH session v4 JSONL → TrajectoryRecord 列表（16 必填字段，回放派生）。"""
    rows = _read_ndjson(session_path)
    session_id: str | None = None
    model_id = "unknown"
    calls: dict[str, dict[str, Any]] = {}
    results: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    turn_end: dict[str, Any] | None = None

    for row in rows:
        rtype = row.get("type")
        data = row.get("data") or {}
        if rtype == "session":
            session_id = str(row.get("id") or "unknown-session")
        elif rtype == "request/header":
            header = data.get("header") or {}
            model_id = str((header.get("config") or {}).get("model") or model_id)
        elif rtype == "tool/call":
            call_id = str(data.get("callId") or "")
            calls[call_id] = {
                "call_id": call_id,
                "tool": data.get("name"),
                "arguments": data.get("arguments"),
                "turn": data.get("turn"),
                "step": data.get("step"),
                "time": row.get("time"),
            }
            order.append(call_id)
        elif rtype == "tool/result":
            msg = data.get("message") or {}
            call_id = str(msg.get("toolCallId") or data.get("callId") or "")
            results[call_id] = {
                "text": _text_of(msg),
                "time": row.get("time"),
                "status": "completed",
            }
        elif rtype == "turn/end":
            turn_end = data.get("reason")

    task_id = f"replay-{session_id or Path(session_path).stem}"
    records: list[dict[str, Any]] = []
    for call_id in order:
        call = calls[call_id]
        raw_args = call.get("arguments")
        try:
            args_obj = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
        except json.JSONDecodeError:
            args_obj = {"raw": raw_args}
        result = results.get(call_id)
        latency = 0
        if result and call.get("time") is not None and result.get("time") is not None:
            latency = max(0, int(result["time"]) - int(call["time"]))
        tool = str(call.get("tool") or "unknown")
        protocol = "mcp" if tool.startswith("mcp__") else "builtin"
        records.append(
            {
                "task_id": task_id,
                "session_id": session_id or "unknown-session",
                "step": int(call.get("step") or 1),
                "tool": tool,
                "protocol": protocol,
                "args_digest": _digest(args_obj),
                "result_digest": _digest(result["text"]) if result else None,
                "verdict": "allow" if result else "deny",
                "approval_id": None,
                "latency_ms": latency,
                "tokens": 0,
                "dedup_hit": False,
                "error_kind": None,
                "model_id": model_id,
                "prompt_fingerprint": "replay:no-prompt",
                "policy_fingerprint": "replay:no-policy",
                "attempt": 1,
                "traj_id": f"{task_id}:{int(call.get('step') or 1)}:{tool}",
                "kind": "tool_call",
                "trace_id": f"replay:{session_id}",
                "clearance": "unknown",
                "tenant_id": "unknown",
                "label": None,
                "review": None,
                "replay_derived": True,
            }
        )
    meta = {
        "source_session": str(session_path),
        "session_id": session_id,
        "task_id": task_id,
        "model_id": model_id,
        "tool_calls": len(records),
        "turn_end": turn_end,
        "verdict_source": "result_derived",
        "note": "回放不调模型；verdict 由 tool/result 是否存在派生，不是策略原始裁决",
    }
    return records, meta


def replay(session_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
    """离线回放：会话 → 轨迹 + 指标（复用 eval/trajectory_metrics.py，只读导入）。"""
    records, meta = session_to_records(session_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    traj = out / "trajectory.jsonl"
    with traj.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")

    metrics_mod = _load_metrics_module()
    valid, invalid, total = metrics_mod.load_records(traj)
    metrics = metrics_mod.compute(valid, invalid=invalid)
    metrics["_replay"] = {
        "records": total,
        "invalid": len(invalid),
        "task_id": meta["task_id"],
        "verdict_source": meta["verdict_source"],
    }
    (out / "metrics.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (out / "replay-meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [f"# 回放时间线：`{meta['session_id']}`", "", f"- 工具调用：{len(records)}", ""]
    for rec in sorted(records, key=lambda r: r["step"]):
        lines.append(f"- step {rec['step']}: `{rec['tool']}` · {rec['latency_ms']} ms")
    (out / "timeline.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"meta": meta, "metrics": metrics, "out": str(out)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Rollout：录制（需 GPU）与离线回放")
    sub = ap.add_subparsers(dest="cmd", required=True)

    rec = sub.add_parser("record", help="录制一次 headless 运行（默认 dry-run）")
    rec.add_argument("--task", required=True)
    rec.add_argument("--out", required=True)
    rec.add_argument("--execute", action="store_true", help="真正执行（需要 GPU/真实端点）")
    rec.add_argument("--profile", default="m2-closed")
    rec.add_argument("--permission-mode", default="read-only")
    rec.add_argument("--approval-policy", default="ask")
    rec.add_argument("--timeout-s", type=int, default=120)

    rep = sub.add_parser("replay", help="离线回放会话（不调模型）")
    rep.add_argument("--session", required=True)
    rep.add_argument("--out", required=True)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "record":
            result = record(
                args.task,
                args.out,
                execute=args.execute,
                profile=args.profile,
                permission_mode=args.permission_mode,
                approval_policy=args.approval_policy,
                timeout_s=args.timeout_s,
            )
            print(f"[rollout] record executed={result['executed']}")
            return 0
        result = replay(args.session, args.out)
        print(
            f"[rollout] replay tools={result['meta']['tool_calls']} "
            f"steps_per_task={result['metrics'].get('steps_per_task')}"
        )
        return 0
    except RolloutError as exc:
        print(f"[rollout] ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
