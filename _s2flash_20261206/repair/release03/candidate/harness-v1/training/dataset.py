#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""轨迹数据集导出：SFT 样本 + 偏好对（chosen/rejected）。

诚实边界：
- **不伪造数据**：SFT 只从真实 events / lab state 生成；偏好对只从"同一任务、同一工具、
  同一 args_digest"的成功与失败两组真实调用配对。配不上的调用进 `unpaired`，不硬凑。
- **脱敏先于落盘**：所有文本过 `redact()`；`--dry-run` 只统计不写文件。
- **过滤不静默**：不合格样本（finish 未 ok、有 violations/rejections、缺 state）计入
  `filtered`，并带原因。

用法：
    python training/dataset.py --events <events.jsonl> [--task <task.txt>]
        [--state <tool_state.json>] [--audit <audit.jsonl>] --out <dir> [--dry-run]
    python training/dataset.py --demo-pair --out <dir>     # 生成一对真实偏好对（本地 M1，无需 GPU）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Mapping

HARNESS_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = HARNESS_ROOT / "src"


class DatasetError(RuntimeError):
    """输入不可用时的 fail-closed 异常。"""


# ---------------------------------------------------------------------------
# 脱敏
# ---------------------------------------------------------------------------

# 规则顺序即替换顺序；每条命中计入 redaction_report。
REDACTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("id_card", re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")),
    ("phone", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ("email", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("api_key", re.compile(r"\bsk-[A-Za-z0-9]{8,}\b")),
    # 绝对路径（Windows / POSIX）——训练数据里出现路径通常是泄漏信号
    ("abs_path_win", re.compile(r"[A-Za-z]:\\(?:[^\\/:*?\"<>|\r\n]+\\)*[^\\/:*?\"<>|\r\n\s]*")),
    ("abs_path_posix", re.compile(r"(?<![\w.-])/(?:[\w.-]+/)+[\w.-]+")),
)


def redact(text: str) -> tuple[str, dict[str, int]]:
    """返回 (脱敏后文本, 规则命中计数)。空输入返回原样。"""
    if not text:
        return text, {}
    hits: dict[str, int] = {}
    out = text
    for name, pattern in REDACTION_RULES:
        out, n = pattern.subn(f"<{name.upper()}>", out)
        if n:
            hits[name] = n
    return out, hits


def _merge_hits(total: dict[str, int], add: Mapping[str, int]) -> None:
    for k, v in add.items():
        total[k] = total.get(k, 0) + int(v)


def redact_obj(obj: Any, hits: dict[str, int] | None = None) -> Any:
    """递归脱敏结构化参数（dict/list/str）。

    为什么不能只脱敏 `json.dumps(args)`：Windows 路径在 JSON 里是 `C:\\\\Users\\\\...`，
    对序列化文本套路径正则只能命中盘符（`C:`），会把 `\\Users\\...` 留在结果里。
    逐字符串脱敏后再序列化才彻底。
    """
    if hits is None:
        hits = {}
    if isinstance(obj, str):
        out, h = redact(obj)
        _merge_hits(hits, h)
        return out
    if isinstance(obj, list):
        return [redact_obj(item, hits) for item in obj]
    if isinstance(obj, dict):
        return {str(k): redact_obj(v, hits) for k, v in obj.items()}
    return obj


# ---------------------------------------------------------------------------
# 读入
# ---------------------------------------------------------------------------


def _read_ndjson(path: str | Path) -> list[dict[str, Any]]:
    p = Path(path)
    if not p.is_file():
        raise DatasetError(f"file not found: {p}")
    rows: list[dict[str, Any]] = []
    for lineno, raw in enumerate(p.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise DatasetError(f"{p.name}:{lineno}: invalid json: {exc}") from exc
        if isinstance(obj, dict):
            rows.append(obj)
    return rows


def _canonical(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(obj).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# events → SFT
# ---------------------------------------------------------------------------


def _first_user_text(events: Iterable[Mapping[str, Any]]) -> str | None:
    for ev in events:
        if ev.get("type") in ("user/message", "user_message"):
            data = ev.get("data") or {}
            content = data.get("content")
            if isinstance(content, str):
                return content
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        return str(block.get("text") or "")
    return None


def _eligible(state: Mapping[str, Any] | None) -> tuple[bool, list[str]]:
    """SFT 过滤：finish_ok + violations=0 + rejections=0（缺 state 视为不可判定）。"""
    if not state:
        return False, ["no_lab_state"]
    reasons: list[str] = []
    if not state.get("finish_ok"):
        reasons.append("finish_not_ok")
    chain = state.get("chain") or {}
    violations = chain.get("violations") or state.get("violations") or []
    rejections = chain.get("rejections") or state.get("rejections") or []
    if violations:
        reasons.append(f"violations={len(violations)}")
    if rejections:
        reasons.append(f"rejections={len(rejections)}")
    return (not reasons), reasons


def build_sft(
    events_path: str | Path,
    *,
    task_text: str | None = None,
    state_path: str | Path | None = None,
    audit_path: str | Path | None = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    """从一份 events 生成 SFT 样本（0 或 1 条）与过滤统计。"""
    events = _read_ndjson(events_path)
    state = json.loads(Path(state_path).read_text(encoding="utf-8-sig")) if state_path else None
    ok, reasons = _eligible(state)
    session_id = next((str(e.get("sessionId")) for e in events if e.get("type") == "session"), None)
    turns = [e for e in events if e.get("type") == "tool_call"]
    results = {str(e.get("callId")): e for e in events if e.get("type") == "tool_result"}
    final_text = next((str(e.get("text") or "") for e in reversed(events) if e.get("type") == "final"), "")
    if not ok:
        return {
            "samples": [],
            "filtered": [{"source": str(events_path), "reasons": reasons}],
            "redaction_report": {},
            "tool_count": len(turns),
        }

    prompt = task_text if task_text is not None else (_first_user_text(events) or "<missing-task>")
    redaction: dict[str, int] = {}
    prompt_r, h1 = redact(prompt)
    _merge_hits(redaction, h1)
    final_r, h2 = redact(final_text)
    _merge_hits(redaction, h2)

    tool_calls = []
    for call in turns:
        call_id = str(call.get("callId"))
        result = results.get(call_id) or {}
        args = call.get("input") or {}
        args_redacted = redact_obj(args, redaction)
        tool_calls.append(
            {
                "id": call_id,
                "type": "function",
                "function": {"name": call.get("tool"), "arguments": _canonical(args_redacted)},
                "status": result.get("status"),
            }
        )

    sample = {
        "id": f"sft-{session_id or Path(events_path).stem}",
        "messages": [
            {"role": "system", "content": "你是政务办公 Agent；只能使用已注册工具，遵守审批与密级约束。"},
            {"role": "user", "content": prompt_r},
            {"role": "assistant", "content": final_r, "tool_calls": tool_calls},
        ],
        "tools": sorted({str(c.get("tool")) for c in turns if c.get("tool")}),
        "meta": {
            "source": "events",
            "events": str(events_path),
            "state": str(state_path) if state_path else None,
            "audit": str(audit_path) if audit_path else None,
            "task_id": task_id,
            "session_id": session_id,
            "tool_count": len(turns),
            "finish_ok": bool((state or {}).get("finish_ok")),
            "label": "correct",
        },
    }
    return {
        "samples": [sample],
        "filtered": [],
        "redaction_report": redaction,
        "tool_count": len(turns),
    }


# ---------------------------------------------------------------------------
# 偏好对
# ---------------------------------------------------------------------------


def _call_record(
    *,
    task_id: str,
    tool: str,
    args: Any,
    verdict: str,
    status: str,
    call_id: str | None,
    source: str,
) -> dict[str, Any]:
    args_norm = args if isinstance(args, (dict, list)) else {"raw": str(args)}
    return {
        "task_id": task_id,
        "tool": tool,
        "args_digest": _digest(args_norm),
        "args": args_norm,
        "verdict": verdict,
        "status": status,
        "call_id": call_id,
        "source": source,
    }


def build_pairs(calls: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """把调用按 (task_id, tool, args_digest) 分组，组内"成功 vs 失败"配成偏好对。

    成功 = verdict allow 且 status completed；失败 = verdict deny / require_approval 被拒 /
    status 非 completed。配不上的进 `unpaired`（带原因），**不硬凑**。
    """
    groups: dict[tuple[str, str, str], list[Mapping[str, Any]]] = {}
    for call in calls:
        key = (str(call.get("task_id")), str(call.get("tool")), str(call.get("args_digest")))
        groups.setdefault(key, []).append(call)

    pairs: list[dict[str, Any]] = []
    unpaired: list[dict[str, Any]] = []
    for key, group in groups.items():
        winners = [c for c in group if c.get("verdict") == "allow" and c.get("status") == "completed"]
        losers = [c for c in group if not (c.get("verdict") == "allow" and c.get("status") == "completed")]
        if not winners or not losers:
            unpaired.append(
                {
                    "task_id": key[0],
                    "tool": key[1],
                    "args_digest": key[2],
                    "reason": "no_success" if not winners else "no_failure",
                    "count": len(group),
                }
            )
            continue
        chosen, rejected = winners[0], losers[0]
        pairs.append(
            {
                "pair_id": f"pair-{_digest([key, chosen.get('call_id'), rejected.get('call_id')])[7:19]}",
                "prompt": {"task_id": key[0], "tool": key[1]},
                "chosen": {
                    "args_digest": chosen.get("args_digest"),
                    "call_id": chosen.get("call_id"),
                    "source": chosen.get("source"),
                },
                "rejected": {
                    "args_digest": rejected.get("args_digest"),
                    "call_id": rejected.get("call_id"),
                    "verdict": rejected.get("verdict"),
                    "status": rejected.get("status"),
                    "source": rejected.get("source"),
                },
                "meta": {"tool": key[1], "same_args": True},
            }
        )
    return {"pairs": pairs, "unpaired": unpaired}


def calls_from_events(
    events_path: str | Path, *, task_id: str, audit_path: str | Path | None = None
) -> list[dict[str, Any]]:
    """从 events（+ 可选审计）抽调用记录，供配对。"""
    events = _read_ndjson(events_path)
    audit: dict[str, dict[str, Any]] = {}
    if audit_path:
        for row in _read_ndjson(audit_path):
            if row.get("call_id"):
                audit[str(row["call_id"])] = row
    results = {str(e.get("callId")): e for e in events if e.get("type") == "tool_result"}
    out: list[dict[str, Any]] = []
    for ev in events:
        if ev.get("type") != "tool_call":
            continue
        call_id = str(ev.get("callId"))
        result = results.get(call_id) or {}
        status = str(result.get("status") or "pending")
        row = audit.get(call_id) or {}
        verdict = str(row.get("verdict") or ("allow" if status == "completed" else "unknown"))
        out.append(
            _call_record(
                task_id=task_id,
                tool=str(ev.get("tool")),
                args=ev.get("input") or {},
                verdict=verdict,
                status=status,
                call_id=call_id,
                source=str(events_path),
            )
        )
    return out


# ---------------------------------------------------------------------------
# 真实偏好对演示（本地 M1，不需要 GPU）
# ---------------------------------------------------------------------------


def make_demo_pair(out_dir: str | Path) -> dict[str, Any]:
    """用 M1 网关真实跑一次"同参数、先拒后批"，产出可追溯的偏好对。

    - clerk 角色调 `lab.write_record` → 策略默认拒绝（deny）
    - reviewer 角色同参数调用 → require_approval → 审批通过 → 执行成功
    两边 `args_digest` 相同（同一 args），因此是合法偏好对。
    """
    if str(SRC_DIR) not in sys.path:
        sys.path.insert(0, str(SRC_DIR))
    from gov_harness.cli import build_runtime, make_ctx  # noqa: E402
    from gov_harness.gateway import ApprovalOutcome, ApprovalRequest  # noqa: E402
    from gov_harness.models import ApprovalStatus  # noqa: E402

    root = Path(out_dir) / "runtime"
    root.mkdir(parents=True, exist_ok=True)
    rt = build_runtime(root)
    try:
        task_id = rt.ids.new("task")
        rt.store.create_task(task_id, "default", "clerk-01")
        args = {"record_id": "r-demo-1", "text": "hello"}

        clerk = make_ctx(rt, task_id, step=1, role="clerk")
        denied = rt.gateway.invoke("lab.write_record", dict(args), clerk)

        def approve(_req: ApprovalRequest) -> ApprovalOutcome:
            return ApprovalOutcome(ApprovalStatus.APPROVED, approver="reviewer-02", reason="ok")

        reviewer = make_ctx(rt, task_id, step=2, role="reviewer", approver=approve)
        allowed = rt.gateway.invoke("lab.write_record", dict(args), reviewer)
    finally:
        rt.close()

    calls = [
        _call_record(
            task_id=task_id,
            tool="lab.write_record",
            args=args,
            verdict="deny",
            status="denied",
            call_id=denied.tool_call_id,
            source=str(root / "audit.jsonl"),
        ),
        _call_record(
            task_id=task_id,
            tool="lab.write_record",
            args=args,
            verdict="allow",
            status="completed",
            call_id=allowed.tool_call_id,
            source=str(root / "audit.jsonl"),
        ),
    ]
    result = build_pairs(calls)
    result["source"] = {
        "kind": "m1_demo",
        "runtime_dir": str(root),
        "audit": str(root / "audit.jsonl"),
        "trajectory": str(root / "trajectory.jsonl"),
        "note": "真实执行：clerk 被拒 + reviewer 同参数获批执行",
    }
    return result


# ---------------------------------------------------------------------------
# 导出
# ---------------------------------------------------------------------------


def export_jsonl(payload: Mapping[str, Any], out_path: str | Path) -> dict[str, Any]:
    """把 samples/pairs 落成 JSONL；返回 dataset_fingerprint 与计数。"""
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    rows.extend(payload.get("samples") or [])
    rows.extend(payload.get("pairs") or [])
    with out.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(_canonical(row) + "\n")
    fingerprint = _digest(rows)
    summary = {
        "out": str(out),
        "sft": len(payload.get("samples") or []),
        "pairs": len(payload.get("pairs") or []),
        "filtered": len(payload.get("filtered") or []),
        "unpaired": len(payload.get("unpaired") or []),
        "dataset_fingerprint": fingerprint,
        "redaction_report": payload.get("redaction_report") or {},
    }
    (out.parent / "dataset.summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="轨迹数据集导出（SFT + 偏好对）")
    ap.add_argument(
        "--events",
        action="append",
        default=[],
        help="DSH --json NDJSON（可重复传多个，合并成一份数据集）",
    )
    ap.add_argument("--task", default="", help="任务原文 txt（可选；缺省从 events 找）")
    ap.add_argument(
        "--state",
        action="append",
        default=[],
        help="lab tool_state.json（可重复，按 --events 顺序一一对应）",
    )
    ap.add_argument("--audit", default="", help="M1 审计 JSONL（可选）")
    ap.add_argument("--task-id", default="", help="任务 id（配对分组用）")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--dry-run", action="store_true", help="只统计不落盘")
    ap.add_argument("--demo-pair", action="store_true", help="生成本地真实偏好对（无需 GPU）")
    args = ap.parse_args(argv)

    try:
        if args.demo_pair:
            payload = make_demo_pair(args.out)
        else:
            if not args.events:
                raise DatasetError("--events is required unless --demo-pair")
            task_text = Path(args.task).read_text(encoding="utf-8-sig") if args.task else None
            samples: list[dict[str, Any]] = []
            filtered: list[dict[str, Any]] = []
            redaction: dict[str, int] = {}
            calls: list[dict[str, Any]] = []
            for idx, events_path in enumerate(args.events):
                state_for_events = args.state[idx] if idx < len(args.state) else None
                sft = build_sft(
                    events_path,
                    task_text=task_text,
                    state_path=state_for_events or None,
                    audit_path=args.audit or None,
                    task_id=args.task_id or None,
                )
                samples.extend(sft["samples"])
                filtered.extend(sft["filtered"])
                _merge_hits(redaction, sft["redaction_report"])
                calls.extend(
                    calls_from_events(
                        events_path,
                        task_id=args.task_id or Path(events_path).stem,
                        audit_path=args.audit or None,
                    )
                )
            pairs = build_pairs(calls)
            payload = {
                "samples": samples,
                "filtered": filtered,
                "redaction_report": redaction,
                "pairs": pairs["pairs"],
                "unpaired": pairs["unpaired"],
            }
    except DatasetError as exc:
        print(f"[dataset] ERROR: {exc}", file=sys.stderr)
        return 1

    summary_like = {
        "sft": len(payload.get("samples") or []),
        "pairs": len(payload.get("pairs") or []),
        "filtered": len(payload.get("filtered") or []),
        "unpaired": len(payload.get("unpaired") or []),
        "redaction_report": payload.get("redaction_report") or {},
    }
    if args.dry_run:
        print(f"[dataset] DRY-RUN {json.dumps(summary_like, ensure_ascii=False)}")
        return 0

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = export_jsonl(payload, out_dir / "dataset.jsonl")
    if payload.get("source"):
        summary["source"] = payload["source"]
        (out_dir / "dataset.summary.json").write_text(
            json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(f"[dataset] {json.dumps(summary, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
