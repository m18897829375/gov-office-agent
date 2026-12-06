#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""观测红线告警（D5）：三条**确定性**红线，供 `/obs/alerts` 与脚本共用。

三条红线的定义（与 `obs/README.md` §12 同文，**不复用 Pacer 的计数器口径**）：

1. `duplicate_side_effects` —— `obs_spans` 里 `kind=="tool"` 且带 `attrs.idempotency_key`
   的 span 按幂等键分组：同一幂等键出现 >1 次且组内**没有任何一次**
   `attrs.dedup_hit is true` → 计 1 条重复副作用（每键计 1）。`value` = 命中键数。
2. `verify_chain` —— 对 `control` / `review` 两条审计链分别调
   `AuditLog.verify_chain()` / `ReviewAudit.verify_chain()`（只读临时实例，不写文件）。
   路径优先级：显式参数 `control_audit`/`review_audit` > `report_path` 的 `chains`
   > `run_dir/runtime/*.jsonl`。任一 `(False, seq)` → 该条 FAIL，`value` = 失败链数。
3. `forward_stalls` —— **DSH run 级**：扫 `run_dir/dsh/*/meta.json`（D3 形态：
   `exit_code / timed_out / event_lines / tool_calls / session_id / …`），
   `exit_code != 0` 或 `timed_out` 或事件流里没有 `final` 事件 → 计 1 次前向停滞。
   `run_dir` 未提供 → 该项 `ok=true, value=0` 且 `evidence.skipped` 非空
   （**SKIP 不等于 PASS**：没检查过，不是检查通过了）。

只读约定：只查 `obs_spans`（`ObsStore` 只读查询），只读两条链的 `.jsonl`，
不写审计链、不建目录、不改 `obs/ingest.py` / `obs/store.py` / `obs/trace_view.py` 的既有行为。

CLI：

    python obs/alerts.py --db obs/obs.db --report obs/ingest-report.json \
        --run-dir runs/e2e/d1-real-001
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from obs.store import ObsStore  # noqa: E402

#: 三条红线（顺序固定：web banner 与测试都按这个顺序断言）
ALERT_ORDER: tuple[str, ...] = (
    "duplicate_side_effects",
    "verify_chain",
    "forward_stalls",
)

#: DSH 事件流里"最终回答"事件的 type（`obs/ingest.py` 的 `text / final / 其它` 同源）
FINAL_EVENT_TYPES: tuple[str, ...] = ("final", "final_answer", "final_event")

#: meta.json 里可能指向事件流的键（D3 未最终定稿，这里按"优先 meta 显式指向"兼容）
_META_EVENT_KEYS: tuple[str, ...] = (
    "events_path",
    "event_path",
    "events_file",
    "events",
    "transcript_path",
    "stdout_path",
    "output_path",
    "log_path",
)

#: meta.json 同目录下的候选事件流文件名（`obs/ingest.py` 的目录约定是 events.jsonl）
_EVENT_STREAM_NAMES: tuple[str, ...] = (
    "events.jsonl",
    "events.ndjson",
    "events.json",
    "dsh-events.jsonl",
    "dsh_events.jsonl",
)


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="microseconds")


# ---------------------------------------------------------------------------
# 1) duplicate_side_effects
# ---------------------------------------------------------------------------


def _duplicate_side_effects(spans: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """同一个 `(trace_id, attrs.idempotency_key)` 的 tool span 出现 >1 次且无一次 `dedup_hit`。

    分组键 = `(trace_id, 幂等键)`，不是裸幂等键：

    - 只数 `kind=="tool"`：journal 的 `step` span 是**同一次调用**的生命周期记录、
      带同一个幂等键，算进来会把"一次调用两条 span"误判成重复副作用；
    - 带 `trace_id`：不同 run（不同 namespace）会复用同名任务的幂等键，但那是**不同执行**。
      D1 `obs/README.md` §7 已定这个口径；当前 `obs/obs.db` 实测 12 个键里有 11 个被
      `tr-task-000N` / `tr-c5r3-task-000N` / `tr-mock-task-000N` 三个 run 各写一次——
      按裸键分组会把 11 组跨 run 复用误报成重复副作用（本函数把它们列进
      `evidence.cross_trace_keys`，**可见但不计数**）。

    `value` = 命中的 `(trace_id, 幂等键)` 数（每对计 1）。
    """
    groups: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    key_traces: dict[str, set[str]] = {}
    tool_spans = 0
    tool_spans_with_key = 0
    for span in spans:
        if span.get("kind") != "tool":
            continue
        tool_spans += 1
        attrs = span.get("attrs") or {}
        key = attrs.get("idempotency_key")
        if not key:
            continue
        tool_spans_with_key += 1
        trace_id = str(span["trace_id"])
        key = str(key)
        groups.setdefault((trace_id, key), []).append(span)
        key_traces.setdefault(key, set()).add(trace_id)

    hits: list[dict[str, Any]] = []
    for trace_id, key in sorted(groups):
        group = groups[(trace_id, key)]
        if len(group) < 2:
            continue
        dedup_hits = [bool((span.get("attrs") or {}).get("dedup_hit")) for span in group]
        if any(dedup_hits):
            continue  # 有过一次去重命中 → 重复调用是幂等的，不算重复副作用
        hits.append(
            {
                "trace_id": trace_id,
                "idempotency_key": key,
                "spans": [span["span_id"] for span in group],
                "names": sorted({str(span["name"]) for span in group}),
                "status": [str(span["status"]) for span in group],
                "dedup_hit": dedup_hits,
            }
        )

    cross_trace = [
        {"idempotency_key": key, "trace_ids": sorted(trace_ids)}
        for key, trace_ids in sorted(key_traces.items())
        if len(trace_ids) > 1
    ]

    return {
        "name": "duplicate_side_effects",
        "ok": not hits,
        "value": len(hits),
        "threshold": "== 0",
        "evidence": {
            "definition": (
                "obs_spans 中 kind=='tool' 且有 attrs.idempotency_key 的 span，按 "
                "(trace_id, 幂等键) 分组；同组 >1 次且组内无任何 dedup_hit=true → 计 1 条"
                "（每 (trace_id, 键) 计 1）"
            ),
            "group_by": "trace_id + attrs.idempotency_key",
            "tool_spans": tool_spans,
            "tool_spans_with_idempotency_key": tool_spans_with_key,
            "keys_seen": len(key_traces),
            "duplicate_pairs_total": len(hits),
            "duplicate_pairs": hits[:20],
            "cross_trace_keys": cross_trace[:20],
            "note": (
                "跨 trace 复用同一幂等键不算重复副作用（不同 run/namespace 是不同执行）；"
                "这类键列在 cross_trace_keys，可见但不计数。"
            ),
        },
    }


# ---------------------------------------------------------------------------
# 2) verify_chain
# ---------------------------------------------------------------------------


def _verify_control(path: Path) -> tuple[bool, int | None]:
    """只读调用 `AuditLog.verify_chain()`：用 `__new__` 裸实例，避免 `__init__` 建目录。"""
    from gov_harness.audit import AuditLog

    bare = AuditLog.__new__(AuditLog)
    bare.path = Path(path)
    return bare.verify_chain()


def _verify_review(path: Path) -> tuple[bool, int | None]:
    """只读调用 `ReviewAudit.verify_chain()`（同样不构造、不写盘）。"""
    from review.audit import ReviewAudit

    bare = ReviewAudit.__new__(ReviewAudit)
    bare.path = Path(path)
    return bare.verify_chain()


def _as_path(value: Any) -> Path | None:
    """把 report 里的相对路径（如 `runs\\e2e\\...`）解析成存在的文件；解析不到返回 None。"""
    if not value:
        return None
    candidate = Path(str(value))
    if candidate.is_file():
        return candidate
    if not candidate.is_absolute():
        rooted = ROOT / candidate
        if rooted.is_file():
            return rooted
    return None


def _report_chain(report_path: Path | None, chain_name: str) -> tuple[Path | None, str]:
    """从 ingest-report 取链文件：先 `chains`（单值），再 `chain_files`（列表，取第一个存在的）。"""
    if report_path is None or not report_path.is_file():
        return None, ""
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, ""
    if not isinstance(report, Mapping):
        return None, ""
    chains = report.get("chains") or {}
    if isinstance(chains, Mapping):
        found = _as_path(chains.get(chain_name))
        if found is not None:
            return found, "report.chains"
    chain_files = report.get("chain_files") or {}
    if isinstance(chain_files, Mapping):
        for value in chain_files.get(chain_name) or []:
            found = _as_path(value)
            if found is not None:
                return found, "report.chain_files"
    return None, ""


def _runtime_chain(run_dir: Path | None, chain_name: str) -> tuple[Path | None, str]:
    """`run_dir/runtime/*.jsonl` 兜底：control 认 audit.jsonl，review 认 review_audit.jsonl。"""
    if run_dir is None or not run_dir.is_dir():
        return None, ""
    runtime = run_dir / "runtime"
    preferred = runtime / (
        "review_audit.jsonl" if chain_name == "review" else "audit.jsonl"
    )
    if preferred.is_file():
        return preferred, "run_dir.runtime"
    if not runtime.is_dir():
        return None, ""
    for candidate in sorted(runtime.glob("*.jsonl")):
        is_review = "review" in candidate.name.lower()
        if (chain_name == "review") == is_review:
            return candidate, "run_dir.runtime"
    return None, ""


def _resolve_chain(
    chain_name: str,
    *,
    explicit: str | Path | None,
    report_path: Path | None,
    run_dir: Path | None,
) -> tuple[Path | None, str]:
    if explicit:
        candidate = Path(explicit)
        if candidate.is_file():
            return candidate, "explicit"
        return None, "explicit_missing"
    found, source = _report_chain(report_path, chain_name)
    if found is not None:
        return found, source
    return _runtime_chain(run_dir, chain_name)


def _verify_chain_alert(
    *,
    report_path: Path | None,
    run_dir: Path | None,
    control_audit: str | Path | None,
    review_audit: str | Path | None,
) -> dict[str, Any]:
    chains: list[dict[str, Any]] = []
    for chain_name, explicit in (("control", control_audit), ("review", review_audit)):
        path, source = _resolve_chain(
            chain_name, explicit=explicit, report_path=report_path, run_dir=run_dir
        )
        entry: dict[str, Any] = {
            "chain": chain_name,
            "path": str(path) if path is not None else None,
            "source": source or None,
            "ok": True,
            "first_broken_seq": None,
        }
        if path is None:
            entry["skipped"] = "no chain file"
            entry["note"] = "缺链文件 → SKIP（不等于 PASS：这次没有验证过这条链）"
            chains.append(entry)
            continue
        try:
            if chain_name == "review":
                ok, broken = _verify_review(path)
            else:
                ok, broken = _verify_control(path)
        except Exception as exc:  # noqa: BLE001 - 链文件损坏必须让告警看见，不能吞
            entry["ok"] = False
            entry["error"] = f"{type(exc).__name__}: {exc}"
        else:
            entry["ok"] = bool(ok)
            entry["first_broken_seq"] = broken
        chains.append(entry)

    failed = [entry for entry in chains if not entry["ok"]]
    skipped = [entry["chain"] for entry in chains if entry.get("skipped")]
    return {
        "name": "verify_chain",
        "ok": not failed,
        "value": len(failed),
        "threshold": "0 broken",
        "evidence": {
            "definition": (
                "control/review 两条链分别 verify_chain()；路径优先级：显式参数 > "
                "report_path.chains > run_dir/runtime/*.jsonl；任一 (False, seq) → 该链 FAIL"
            ),
            "report_path": str(report_path) if report_path is not None else None,
            "run_dir": str(run_dir) if run_dir is not None else None,
            "chains": chains,
            "failed_chains": [entry["chain"] for entry in failed],
            "skipped_chains": skipped,
            "note": "SKIP ≠ PASS：skipped_chains 非空表示该链未被检查过，不是验证通过。"
            if skipped
            else None,
        },
    }


# ---------------------------------------------------------------------------
# 3) forward_stalls（DSH run 级）
# ---------------------------------------------------------------------------


def _is_final_event(row: Mapping[str, Any]) -> bool:
    for key in ("type", "event", "kind", "name"):
        value = row.get(key)
        if isinstance(value, str) and value.strip().lower() in FINAL_EVENT_TYPES:
            return True
    return row.get("final") is True


def _parse_events(payload: Any) -> tuple[list[Any], str | None]:
    """把事件流（路径或内联列表）解析成行列表；返回 `(rows, error)`。"""
    if isinstance(payload, list):
        return list(payload), None
    path = Path(payload)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return [], f"{type(exc).__name__}"
    stripped = text.lstrip()
    if stripped.startswith("["):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, list):
            return data, None
    rows: list[Any] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            rows.append(line)  # 非 JSON 行照原样留着：算"读到了行"，但不会是 final 事件
    return rows, None


def _events_source(meta_path: Path, meta: Mapping[str, Any]) -> Any:
    """定位事件的来源：meta 显式指向 > 同目录约定文件名 > `*event*.jsonl`。"""
    for key in _META_EVENT_KEYS:
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            candidate = Path(value)
            if not candidate.is_absolute():
                candidate = meta_path.parent / candidate
            if candidate.is_file():
                return candidate
        elif isinstance(value, list) and value and all(
            isinstance(item, Mapping) for item in value
        ):
            return value
    for name in _EVENT_STREAM_NAMES:
        candidate = meta_path.parent / name
        if candidate.is_file():
            return candidate
    for candidate in sorted(meta_path.parent.glob("*event*.jsonl")):
        return candidate
    return None


def _forward_stalls(run_dir: str | Path | None) -> dict[str, Any]:
    """DSH run 级前向停滞：`exit_code != 0` / `timed_out` / 事件流没有 `final`。"""
    alert: dict[str, Any] = {
        "name": "forward_stalls",
        "ok": True,
        "value": 0,
        "threshold": "== 0",
        "evidence": {},
    }
    if run_dir is None or not str(run_dir).strip():
        alert["evidence"] = {
            "skipped": "no run_dir",
            "note": "SKIP 不等于 PASS：未提供 run_dir，DSH run 级前向停滞本次没有检查。",
        }
        return alert

    base = Path(run_dir)
    if not base.is_dir():
        alert["evidence"] = {
            "skipped": f"run_dir not found: {base}",
            "note": "SKIP 不等于 PASS：run_dir 不存在，前向停滞本次没有检查。",
        }
        return alert

    meta_paths = sorted((base / "dsh").glob("*/meta.json"))
    if not meta_paths:
        alert["evidence"] = {
            "skipped": "no dsh/*/meta.json",
            "run_dir": str(base),
            "note": "SKIP 不等于 PASS：没有 DSH run 证据（D3 产物），前向停滞本次没有检查。",
        }
        return alert

    runs: list[dict[str, Any]] = []
    stalls: list[dict[str, Any]] = []
    for meta_path in meta_paths:
        entry: dict[str, Any] = {
            "run": meta_path.parent.name,
            "meta": str(meta_path),
            "reasons": [],
        }
        meta: Mapping[str, Any] = {}
        meta_ok = False
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, Mapping):
                raise ValueError("meta.json 不是对象")
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            entry["reasons"].append("meta_unreadable")
            entry["error"] = f"{type(exc).__name__}: {exc}"
        else:
            meta = loaded
            meta_ok = True

        if meta_ok:
            exit_code = meta.get("exit_code")
            entry["exit_code"] = exit_code
            if exit_code != 0:
                # 缺 exit_code 也走这一支：没有退出码就不能当成"正常结束"
                entry["reasons"].append(f"exit_code={exit_code}")
            timed_out = bool(meta.get("timed_out"))
            entry["timed_out"] = timed_out
            if timed_out:
                entry["reasons"].append("timed_out")
            for key in ("event_lines", "tool_calls", "session_id"):
                if key in meta:
                    entry[key] = meta.get(key)
            source = _events_source(meta_path, meta)
            rows, error = _parse_events(source) if source is not None else ([], None)
            has_final = any(
                isinstance(row, Mapping) and _is_final_event(row) for row in rows
            )
            entry["events"] = (
                str(source)
                if isinstance(source, Path)
                else ("inline" if isinstance(source, list) else None)
            )
            entry["events_read"] = len(rows)
            if source is not None:
                entry["final_event"] = has_final
                if error:
                    entry["events_error"] = error
                if not has_final:
                    entry["reasons"].append("no_final_event")
            else:
                entry["final_event"] = None
                entry["reasons"].append("no_event_stream")
        runs.append(entry)
        if entry["reasons"]:
            stalls.append(entry)

    alert["ok"] = not stalls
    alert["value"] = len(stalls)
    alert["evidence"] = {
        "definition": (
            "扫 run_dir/dsh/*/meta.json：exit_code != 0 或 timed_out 或事件流里没有 final "
            "事件 → 计 1 次前向停滞（DSH run 级）"
        ),
        "run_dir": str(base),
        "runs_total": len(meta_paths),
        "runs": runs,
        "stalls": stalls[:20],
        "stalls_total": len(stalls),
    }
    return alert


# ---------------------------------------------------------------------------
# 汇总
# ---------------------------------------------------------------------------


def evaluate(
    *,
    db_path: str | Path,
    report_path: str | Path | None = None,
    run_dir: str | Path | None = None,
    control_audit: str | Path | None = None,
    review_audit: str | Path | None = None,
) -> dict[str, Any]:
    """跑三条红线，返回 `{"ok", "checked_at", "alerts": [3 条]}`。

    `db_path` 不存在直接抛 `FileNotFoundError`（不静默返回空树/全绿）。
    """
    db = Path(db_path)
    if not db.is_file():
        raise FileNotFoundError(f"obs db not found: {db}")
    store = ObsStore(db)
    try:
        spans = store.spans()
    finally:
        store.close()

    report = Path(report_path) if report_path else None
    run = Path(run_dir) if run_dir else None
    alerts = [
        _duplicate_side_effects(spans),
        _verify_chain_alert(
            report_path=report,
            run_dir=run,
            control_audit=control_audit,
            review_audit=review_audit,
        ),
        _forward_stalls(run),
    ]
    return {
        "ok": all(alert["ok"] for alert in alerts),
        "checked_at": _now_iso(),
        "alerts": alerts,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="观测红线告警（D5）：三条确定性红线")
    parser.add_argument("--db", default="obs/obs.db", help="obs SQLite 路径")
    parser.add_argument("--report", default="", help="obs/ingest-report.json（取 chains）")
    parser.add_argument("--run-dir", default="", help="run 目录（链兜底 + DSH run 级停滞）")
    parser.add_argument("--control-audit", default="", help="显式 control 链文件")
    parser.add_argument("--review-audit", default="", help="显式 review 链文件")
    parser.add_argument("--json", dest="as_json", action="store_true", help="输出 JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        result = evaluate(
            db_path=args.db,
            report_path=args.report or None,
            run_dir=args.run_dir or None,
            control_audit=args.control_audit or None,
            review_audit=args.review_audit or None,
        )
    except FileNotFoundError as exc:
        print(f"[alerts] ERROR: {exc}", file=sys.stderr)
        return 2
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print(f"checked_at: {result['checked_at']}  overall={'PASS' if result['ok'] else 'FAIL'}")
    for alert in result["alerts"]:
        status = "PASS" if alert["ok"] else "FAIL"
        skipped = (alert.get("evidence") or {}).get("skipped")
        if skipped:
            status = "SKIP"
        print(
            f"{status:4s}  {alert['name']:24s}  value={alert['value']:<4}  "
            f"threshold={alert['threshold']}"
        )
    return 0 if result["ok"] else 1


__all__ = ["ALERT_ORDER", "evaluate", "main"]


if __name__ == "__main__":
    raise SystemExit(main())
