#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""观测摄取（D1）：把多源证据归一成 8 类 span，写入 `obs/obs.db`。

设计口径（与 `obs/trace_tree.py` 一致，不另造第二套）：

- **trace_id** = `tr-` + (`<namespace>-` if namespace else "") + `task_id`；
  默认（无 namespace）就是 `tr-task-0001`。拿不到 task 的 `requests.jsonl` /
  `http.ndjson` 行落到 `tr-<run_id>-unattributed`，**计入 spans 并列进 report**，
  不静默丢弃。
- **span_id** = `sha256(trace_id, kind, source, key)[:16]`（`obs/store.make_span_id`），
  因此同一份证据重复摄取不产生重复 span。
- **时长**：`end_ns`/`start_ns` 任一为 None → `duration_ms=None` +
  `attrs.duration_available=false`；`end_ns < start_ns` → `status="invalid"` +
  `attrs.invalid_duration=true`，`end_ns` 原样保留（不取绝对值、不伪造耗时）。
- **时间**：审计 `ts` 是本地 naive ISO（`datetime.fromisoformat` + 补本机本地时区）；
  DSH session 的 `time` 是 epoch ms（`* 1_000_000`）。
- **未知 kind**：记进 `report.unknown_kinds` 并跳过，不崩溃（D2 的 `finalize.denied`
  已映射成 `revision` / `status=denied`，见 §13 之后的人审链映射）。

D4 追加 `resolve_links()`（join 规则见 `obs/README.md` §13）：以
**`(工具名映射, idempotency_key)`** 为主键，把 DSH 侧调用（`events.jsonl` 的真实
`callId` + `exec-audit.ndjson` 的真实 `session_id`）与网关侧调用（`journal.ndjson` 的
`call_id`＝`tc-xxxx`）写成 `obs_links` 的一行；证据不足时显式落 `heuristic` / `unmatched`，
**不猜、不丢**。`--require-links` 把"join 不全绿"变成非零退出。

用法（任务书 §6.3 的原样调用）：

    python obs/ingest.py --run-dir runs/e2e/c5-real-003 --db obs/obs.db
    python obs/ingest.py --run-dir runs/e2e/c5-mock-002 --db obs/obs.db --namespace mock
    python obs/ingest.py --run-dir runs/demo_m1/approval --db obs/obs.db \
        --namespace m1 --run-id demo_m1-approval
    python obs/ingest.py --run-dir runs/e2e/d3-verify-lead --db obs/obs-dsh.db --require-links
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone, tzinfo
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from obs.pii import describe_value  # noqa: E402
from obs.store import KINDS, ObsStore, canonical_json, make_span_id  # noqa: E402

#: 控制链（gov）闭集：`gov_harness.models.AuditKind` 的 7 类
CONTROL_KINDS: frozenset[str] = frozenset(
    {
        "decision.made",
        "approval.requested",
        "approval.resolved",
        "tool.executed",
        "tool.failed",
        "verify.failed",
        "compensation.applied",
    }
)

#: 人审链闭集：现有 11 类 + D2 追加的 `finalize.denied`（与 `review.audit.REVIEW_KINDS` 同步）
REVIEW_KINDS: frozenset[str] = frozenset(
    {
        "review.submitted",
        "review.resubmitted",
        "review.decided",
        "review.denied_self_review",
        "review.conflict",
        "review.expired",
        "review.gate_blocked",
        "review.invalid_transition",
        "revision.created",
        "revision.restored",
        "task.finalized",
        # D2：未批准就尝试定稿（越权尝试留痕）—— 落 revision span，status=denied
        "finalize.denied",
    }
)

#: 已知但无专属映射的人审 kind（统一落成 revision span，name=kind）
REVIEW_GENERIC: frozenset[str] = frozenset(
    {
        "review.resubmitted",
        "review.denied_self_review",
        "review.conflict",
        "review.expired",
        "review.gate_blocked",
        "review.invalid_transition",
    }
)

#: 无 task 归属的行落这个 trace 后缀
UNATTRIBUTED = "unattributed"

# ---------------------------------------------------------------------------
# D4：join 规则用到的常量（口径见 `obs/README.md` §13）
# ---------------------------------------------------------------------------

#: 工具名映射表：MCP 工具名（`mcp__business__<python 名>`）→ (网关名, write/readonly)。
#: 网关名原样登记一份，因为 `journal` / `mcp-links` / `audit` 里用的是网关名。
TOOL_MAP: dict[str, tuple[str, str]] = {
    "mcp__business__biz_read_context": ("biz.read_context", "readonly"),
    "mcp__business__biz_draft_validate": ("biz.draft.validate", "readonly"),
    "mcp__business__biz_task_status": ("biz.task.status", "readonly"),
    "mcp__business__biz_draft_write": ("biz.draft.write", "write"),
    "mcp__business__biz_draft_submit": ("biz.draft.submit", "write"),
    "mcp__business__biz_revision_revise": ("biz.revision.revise", "write"),
    "biz.read_context": ("biz.read_context", "readonly"),
    "biz.draft.validate": ("biz.draft.validate", "readonly"),
    "biz.task.status": ("biz.task.status", "readonly"),
    "biz.draft.write": ("biz.draft.write", "write"),
    "biz.draft.submit": ("biz.draft.submit", "write"),
    "biz.revision.revise": ("biz.revision.revise", "write"),
}

#: 写工具（走网关 = 有 journal，必须 join）
WRITE_TOOLS: frozenset[str] = frozenset(
    name for name, (_gw, kind) in TOOL_MAP.items() if kind == "write"
)

#: 只读工具（不产 journal、不写 links、不进任何比例的分母）
READONLY_TOOLS: frozenset[str] = frozenset(
    name for name, (_gw, kind) in TOOL_MAP.items() if kind == "readonly"
)

#: 网关侧有调用、但**没有 DSH 来源**的工具（人工触发的 `final.md` 落盘）。
#: 它们不是断链，`join_kind="not_dsh_origin"`，不进分母，但要在 report 里计数。
NOT_DSH_TOOLS: frozenset[str] = frozenset({"scenario.write_artifact"})

#: heuristic 时间窗：`|t_dsh - t_gateway| <= 2s`（2_000_000_000 ns）
HEURISTIC_WINDOW_NS = 2_000_000_000

#: `obs_links.join_kind` 的闭集
LINK_KINDS: tuple[str, ...] = ("exact", "heuristic", "unmatched", "readonly", "not_dsh_origin")

#: 未匹配原因（写进 `evidence.reason`，逐条可见）
UNMATCHED_REASONS: tuple[str, ...] = (
    "no_journal_row",
    "no_dsh_event",
    "ambiguous",
    "tool_map_missing",
)


def map_tool(name: Any) -> tuple[str, str] | None:
    """工具名 → `(网关名, "write"|"readonly")`；**不认识就返回 None（不猜）**。"""
    if name is None:
        return None
    return TOOL_MAP.get(str(name))


def tool_kind(name: Any) -> str | None:
    hit = map_tool(name)
    return hit[1] if hit else None

#: `--run-dir` 自动发现的候选相对路径（根目录优先，回落 `runtime/`）
DISCOVERY: dict[str, tuple[str, ...]] = {
    "audit": ("audit.ndjson", "audit.jsonl", "runtime/audit.jsonl", "runtime/audit.ndjson"),
    "review_audit": ("review_audit.jsonl", "runtime/review_audit.jsonl"),
    "trajectory": (
        "trajectory.ndjson",
        "trajectory.jsonl",
        "runtime/trajectory.ndjson",
        "runtime/trajectory.jsonl",
    ),
    "requests": ("requests.jsonl", "requests.ndjson", "runtime/requests.jsonl"),
    "events": ("events.ndjson", "events.jsonl", "runtime/events.ndjson"),
    "journal": ("journal.ndjson", "journal.jsonl", "runtime/journal.ndjson"),
    "http": ("http.ndjson", "runtime/http.ndjson"),
    "exec_audit": ("exec-audit.ndjson", "runtime/exec-audit.ndjson"),
    "approval_audit": ("approval-audit.ndjson", "runtime/approval-audit.ndjson"),
    "mcp_links": ("mcp-links.ndjson", "runtime/mcp-links.ndjson"),
}

EXPECTED_SOURCES: tuple[str, ...] = (
    "audit",
    "review_audit",
    "trajectory",
    "requests",
    "events",
    "journal",
    "http",
    "exec_audit",
    "approval_audit",
    "mcp_links",
    "dsh_events",
    "dsh_session",
)


# ---------------------------------------------------------------------------
# 时间与读文件
# ---------------------------------------------------------------------------


def local_tz() -> tzinfo:
    """本机本地时区（naive ISO 时间戳补它；与审计写入端同一台机器）。"""
    return datetime.now().astimezone().tzinfo or timezone.utc


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _dt_to_ns(value: datetime) -> int:
    delta = value.astimezone(timezone.utc) - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000


def iso_to_ns(value: Any) -> int | None:
    """本地 naive / 带时区 ISO → epoch ns；解析不了就返回 None（不猜）。"""
    if value is None or value == "":
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=local_tz())
    return _dt_to_ns(parsed)


def ms_to_ns(value: Any) -> int | None:
    """DSH session 的 `time` 是 epoch ms。"""
    if value is None or value == "":
        return None
    try:
        return int(value) * 1_000_000
    except (TypeError, ValueError):
        return None


def ns_to_ms(value: int | None) -> float | None:
    if value is None:
        return None
    return round(int(value) / 1_000_000, 3)


def read_ndjson(path: str | Path) -> tuple[list[dict[str, Any]], int]:
    """读 NDJSON；坏行计数并跳过（文件缺失返回空 + 0）。"""
    target = Path(path)
    rows: list[dict[str, Any]] = []
    bad = 0
    try:
        text = target.read_text(encoding="utf-8-sig")
    except OSError:
        return [], 0
    for raw in text.splitlines():
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            bad += 1
            continue
        if isinstance(obj, dict):
            rows.append(obj)
        else:
            bad += 1
    return rows, bad


def _digest(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def parse_json_object(value: Any) -> dict[str, Any] | None:
    """把"JSON 字符串"解析成 dict；解析不了返回 None（DSH 的 `tool_result.result`）。"""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# 摄取
# ---------------------------------------------------------------------------


class Ingestor:
    def __init__(
        self,
        store: ObsStore,
        *,
        run_id: str,
        namespace: str = "",
        run_dir: Path | None = None,
    ) -> None:
        self.store = store
        self.run_id = run_id
        self.namespace = namespace or ""
        self.run_dir = Path(run_dir) if run_dir is not None else None

        self.sources: dict[str, dict[str, Any]] = {}
        self.unknown_kinds: dict[str, int] = {}
        self.unattributed_llm: list[str] = []
        self.unattributed_http: list[str] = []
        self.unattributed_http_paths: list[dict[str, Any]] = []
        self.invalid_duration_span_ids: set[str] = set()
        self.traces: dict[str, str | None] = {}
        self.chain_files: dict[str, list[str]] = {"control": [], "review": []}
        self.review_split_from_audit = False
        self.notes: list[str] = []

        # 索引
        self.journal_index: dict[tuple[str, str], dict[str, Any]] = {}
        self.request_owner: dict[str, dict[str, Any]] = {}
        self.tool_index_step: dict[tuple[str, str, int], str] = {}
        self.tool_index_plain: dict[tuple[str, str], list[str]] = {}
        self.tool_span_by_call: dict[tuple[str, str], str] = {}
        self.dsh_tool_by_call: dict[tuple[str, str], str] = {}
        self.span_extents: dict[str, tuple[str, str, int | None, int | None]] = {}

        # D4 join 用的原始证据（resolve_links 之前只收集、不写 obs_links）
        self.journal_rows: list[dict[str, Any]] = []
        self.mcp_link_rows: list[dict[str, Any]] = []
        self.dsh_calls: dict[tuple[str, str], dict[str, Any]] = {}
        self.dsh_task_by_call: dict[str, str] = {}
        self.dsh_results: list[dict[str, Any]] = []
        self.exec_session_by_call: dict[str, str] = {}
        self.dsh_call_time: dict[str, int] = {}
        self._meta_cache: dict[str, dict[str, Any]] = {}
        self.dsh_task_attribution: dict[str, dict[str, Any]] = {}
        self.link_report: dict[str, Any] = {}

    # -- 公共 -----------------------------------------------------------
    def trace_for(self, task_id: str | None) -> str:
        if not task_id:
            return f"tr-{self.run_id}-{UNATTRIBUTED}"
        if self.namespace:
            return f"tr-{self.namespace}-{task_id}"
        return f"tr-{task_id}"

    def emit(
        self,
        *,
        trace_id: str,
        kind: str,
        source: str,
        key: str,
        name: str,
        start_ns: int | None = None,
        end_ns: int | None = None,
        status: str = "ok",
        parent_span_id: str | None = None,
        task_id: str | None = None,
        tenant_id: str | None = None,
        revision: int | None = None,
        attrs: Mapping[str, Any] | None = None,
        source_name: str | None = None,
        row_index: int | None = None,
        seq_in_source: int | None = None,
    ) -> str:
        attrs = dict(attrs or {})
        attrs.setdefault("evidence_source", source)
        invalid = False
        if start_ns is None or end_ns is None:
            attrs["duration_available"] = False
        elif int(end_ns) < int(start_ns):
            # 错序：不取绝对值、不伪造耗时；end_ns 原样保留
            attrs["duration_available"] = False
            attrs["invalid_duration"] = True
            status = "invalid"
            invalid = True
        else:
            attrs["duration_available"] = True

        span_id = make_span_id(trace_id, kind, source, key)
        source_ref: dict[str, Any] | None = None
        if source_name is not None:
            source_ref = {"source": source_name, "run_id": self.run_id}
            if row_index is not None:
                source_ref["row"] = int(row_index)
        self.store.upsert_span(
            span_id=span_id,
            trace_id=trace_id,
            kind=kind,
            name=name,
            start_ns=start_ns,
            end_ns=end_ns,
            status=status,
            parent_span_id=parent_span_id,
            task_id=task_id,
            tenant_id=tenant_id,
            revision=revision,
            attrs=attrs,
            source_ref=source_ref,
            seq_in_source=seq_in_source,
        )
        self.traces.setdefault(trace_id, task_id)
        if invalid:
            self.invalid_duration_span_ids.add(span_id)
        self.span_extents[span_id] = (trace_id, kind, start_ns, end_ns)
        return span_id

    def _record(
        self,
        name: str,
        path: str | Path | None,
        *,
        rows: int,
        used: int,
        skipped: int,
        bad_lines: int = 0,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        entry: dict[str, Any] = {
            "path": str(path) if path is not None else None,
            "rows": int(rows),
            "used": int(used),
            "skipped": int(skipped),
        }
        if bad_lines:
            entry["bad_lines"] = int(bad_lines)
        if extra:
            entry.update(extra)
        self.sources[name] = entry

    # -- journal --------------------------------------------------------
    def ingest_journal(self, path: str | Path) -> None:
        rows, bad = read_ndjson(path)
        order: list[tuple[str, str]] = []
        groups: dict[tuple[str, str], dict[str, tuple[dict[str, Any], int]]] = {}
        skipped = 0
        for index, row in enumerate(rows):
            phase = row.get("phase")
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            task_id = row.get("task_id") or payload.get("task_id")
            call_id = payload.get("call_id")
            if phase not in ("begin", "commit") or not task_id or not call_id:
                skipped += 1
                continue
            key = (str(task_id), str(call_id))
            if key not in groups:
                groups[key] = {}
                order.append(key)
            groups[key][str(phase)] = (row, index)

        used = 0
        for task_id, call_id in order:
            phases = groups[(task_id, call_id)]
            begin_row, begin_index = phases.get("begin", (None, None))
            commit_row, commit_index = phases.get("commit", (None, None))
            begin_payload = (begin_row or {}).get("payload") or {}
            commit_payload = (commit_row or {}).get("payload") or {}
            tool = begin_payload.get("tool") or commit_payload.get("tool") or "unknown"
            args = begin_payload.get("args") if isinstance(begin_payload.get("args"), dict) else {}
            subject = begin_payload.get("subject") if isinstance(begin_payload.get("subject"), dict) else {}
            step = _as_int(begin_payload.get("step"))
            revision = _as_int(args.get("revision"))
            start_ns = iso_to_ns((begin_row or {}).get("created_at"))
            end_ns = iso_to_ns((commit_row or {}).get("created_at"))
            anchor = begin_row if begin_row is not None else commit_row
            key_phase = "begin" if begin_row is not None else "commit"
            attrs = {
                "call_id": call_id,
                "tool": tool,
                "step": step if step is not None else _as_int((commit_row or {}).get("step")),
                "idempotency_key": begin_payload.get("idempotency_key")
                or commit_payload.get("idempotency_key"),
                "args_digest": begin_payload.get("args_digest"),
                "result_digest": commit_payload.get("result_digest"),
                "session_id": begin_payload.get("session_id"),
                "tenant_id": subject.get("tenant_id"),
                "autonomy": begin_payload.get("autonomy"),
                "model_id": begin_payload.get("model_id"),
                "prompt_fingerprint": begin_payload.get("prompt_fingerprint"),
                "approval_id": begin_payload.get("approval_id"),
                "artifact": args.get("artifact"),
                "revision": revision,
                "phases": [name for name in ("begin", "commit") if name in phases],
                "begin_missing": begin_row is None,
                "commit_missing": commit_row is None,
                "journal_ids": [
                    (row or {}).get("id") for row in (begin_row, commit_row) if row is not None
                ],
            }
            status = "ok" if (begin_row is not None and commit_row is not None) else "pending"
            span_id = self.emit(
                trace_id=self.trace_for(task_id),
                kind="step",
                source="journal",
                key=f"{key_phase}:{task_id}:{call_id}",
                name=str(tool),
                start_ns=start_ns,
                end_ns=end_ns,
                status=status,
                task_id=task_id,
                tenant_id=subject.get("tenant_id"),
                revision=revision,
                attrs=attrs,
                source_name="journal",
                row_index=begin_index if begin_index is not None else commit_index,
                seq_in_source=_as_int((anchor or {}).get("id")),
            )
            self.journal_index[(task_id, call_id)] = {
                "span_id": span_id,
                "step": attrs["step"],
                "tool": str(tool),
                "args_digest": attrs["args_digest"],
                "session_id": attrs["session_id"],
                "tenant_id": subject.get("tenant_id"),
                "revision": revision,
                "idempotency_key": attrs["idempotency_key"],
            }
            # D4：join 的 journal 侧事实（trace/call/args_digest/idem 一次性记全）
            self.journal_rows.append(
                {
                    "task_id": str(task_id),
                    "gateway_call_id": str(call_id),
                    "tool": str(tool),
                    "idempotency_key": attrs["idempotency_key"],
                    "args_digest": attrs["args_digest"],
                    "trace_id": self.trace_for(task_id),
                    "start_ns": start_ns,
                    "end_ns": end_ns,
                    "step": attrs["step"],
                    "status": status,
                    "phases": attrs["phases"],
                }
            )
            used += len(phases)
        self._record(
            "journal", path, rows=len(rows), used=used, skipped=skipped, bad_lines=bad
        )

    # -- gov / review 审计 ----------------------------------------------
    def _flatten(self, fields: Mapping[str, Any], kind: str) -> dict[str, Any]:
        attrs: dict[str, Any] = dict(fields)
        if kind == "approval.resolved" and "status" in attrs:
            # `fields.status`（approved/rejected）与 span 的 status 列不同名
            attrs["resolution"] = attrs.pop("status")
        return attrs

    def _gov_plan(
        self, row: Mapping[str, Any], *, default_chain: str, row_index: int
    ) -> dict[str, Any] | None:
        kind = row.get("kind")
        if not kind:
            return None
        task_id = row.get("task_id") or row.get("evidence_task_id")
        if not task_id:
            return None
        fields = row.get("fields") if isinstance(row.get("fields"), dict) else {}
        chain = row.get("chain") or ("review" if kind in REVIEW_KINDS else default_chain)
        return {
            "kind": str(kind),
            "chain": "review" if kind in REVIEW_KINDS else str(chain),
            "task_id": str(task_id),
            "seq": _as_int(row.get("seq")),
            "ts_ns": iso_to_ns(row.get("ts")),
            "tool": row.get("tool"),
            "fields": dict(fields),
            "row_index": row_index,
            "trace_id": self.trace_for(str(task_id)),
        }

    def ingest_gov(
        self,
        rows: Iterable[Mapping[str, Any]],
        *,
        source_name: str,
        path: str | Path,
        default_chain: str,
    ) -> dict[str, int]:
        plans: list[dict[str, Any]] = []
        stats = {"rows": 0, "used": 0, "skipped": 0}
        for index, row in enumerate(rows):
            stats["rows"] += 1
            plan = self._gov_plan(row, default_chain=default_chain, row_index=index)
            if plan is None:
                stats["skipped"] += 1
                continue
            kind = plan["kind"]
            if kind not in CONTROL_KINDS and kind not in REVIEW_KINDS:
                self.unknown_kinds[kind] = self.unknown_kinds.get(kind, 0) + 1
                stats["skipped"] += 1
                continue
            plans.append(plan)

        # 配对：同一 (chain, task, tool) 下紧邻的 decision.made → tool.executed/tool.failed
        # 只做这一类"序列相邻且同键"的显式配对，不做任何模糊匹配。
        pending: dict[tuple[str, str, str], dict[str, Any]] = {}
        for plan in plans:
            key = (plan["chain"], plan["task_id"], str(plan["tool"] or ""))
            if plan["kind"] == "decision.made":
                pending[key] = plan
            elif plan["kind"] in ("tool.executed", "tool.failed"):
                decision = pending.pop(key, None)
                if decision is not None:
                    decision["paired_execution_row"] = plan["row_index"]
                    decision["paired_call_id"] = plan["fields"].get("tool_call_id")
                    plan["paired_decision_row"] = decision["row_index"]

        for plan in plans:
            kind = plan["kind"]
            trace_id = plan["trace_id"]
            task_id = plan["task_id"]
            fields = plan["fields"]
            ts_ns = plan["ts_ns"]
            tool = plan["tool"] or fields.get("tool") or ""
            call_id = fields.get("tool_call_id")
            journal = self.journal_index.get((task_id, str(call_id))) if call_id else None
            parent = journal["span_id"] if journal else None
            tenant_id = journal.get("tenant_id") if journal else None
            base = {
                "audit_kind": kind,
                "chain": plan["chain"],
                "seq": plan["seq"],
                "tool": tool,
                "task_id": task_id,
                "row_index": plan["row_index"],
            }

            if kind == "decision.made":
                attrs = {**self._flatten(fields, kind), **base}
                if "paired_execution_row" in plan:
                    attrs["paired_execution_row"] = plan["paired_execution_row"]
                attrs["paired_by"] = "seq_adjacent"
                paired_call = plan.get("paired_call_id")
                paired_journal = (
                    self.journal_index.get((task_id, str(paired_call))) if paired_call else None
                )
                self.emit(
                    trace_id=trace_id,
                    kind="phase",
                    source="gov",
                    key=f"{plan['chain']}:{task_id}:{plan['seq']}",
                    name="decide",
                    start_ns=ts_ns,
                    end_ns=ts_ns,
                    parent_span_id=paired_journal["span_id"] if paired_journal else parent,
                    task_id=task_id,
                    tenant_id=tenant_id,
                    attrs=attrs,
                    source_name=source_name,
                    row_index=plan["row_index"],
                    seq_in_source=plan["seq"],
                )
                stats["used"] += 1
                continue

            if kind == "tool.executed":
                latency = _as_int(fields.get("latency_ms"))
                start_ns = ts_ns - latency * 1_000_000 if (ts_ns is not None and latency) else ts_ns
                attrs = {**self._flatten(fields, kind), **base}
                if journal:
                    attrs["step"] = journal["step"]
                    attrs["args_digest"] = journal["args_digest"]
                    attrs["session_id"] = journal["session_id"]
                    attrs["idempotency_key"] = journal["idempotency_key"]
                attrs["tool_call_id"] = call_id
                if "paired_decision_row" in plan:
                    attrs["paired_decision_row"] = plan["paired_decision_row"]
                span_id = self.emit(
                    trace_id=trace_id,
                    kind="tool",
                    source="gov",
                    key=f"{plan['chain']}:{task_id}:{plan['seq']}",
                    name=str(tool),
                    start_ns=start_ns,
                    end_ns=ts_ns,
                    parent_span_id=parent,
                    task_id=task_id,
                    tenant_id=tenant_id,
                    revision=journal.get("revision") if journal else None,
                    attrs=attrs,
                    source_name=source_name,
                    row_index=plan["row_index"],
                    seq_in_source=plan["seq"],
                )
                if call_id:
                    self.tool_span_by_call[(trace_id, str(call_id))] = span_id
                self._index_tool_span(trace_id, task_id, str(tool), journal, span_id)
                stats["used"] += 1
                continue

            if kind == "tool.failed":
                attrs = {**self._flatten(fields, kind), **base}
                if journal:
                    attrs["step"] = journal["step"]
                    attrs["args_digest"] = journal["args_digest"]
                if "paired_decision_row" in plan:
                    attrs["paired_decision_row"] = plan["paired_decision_row"]
                span_id = self.emit(
                    trace_id=trace_id,
                    kind="tool",
                    source="gov",
                    key=f"{plan['chain']}:{task_id}:{plan['seq']}",
                    name=str(tool),
                    start_ns=ts_ns,
                    end_ns=ts_ns,
                    status="error",
                    parent_span_id=parent,
                    task_id=task_id,
                    tenant_id=tenant_id,
                    attrs=attrs,
                    source_name=source_name,
                    row_index=plan["row_index"],
                    seq_in_source=plan["seq"],
                )
                self._index_tool_span(trace_id, task_id, str(tool), journal, span_id)
                stats["used"] += 1
                continue

            if kind == "verify.failed":
                attrs = {**self._flatten(fields, kind), **base}
                self.emit(
                    trace_id=trace_id,
                    kind="phase",
                    source="gov",
                    key=f"{plan['chain']}:{task_id}:{plan['seq']}",
                    name="verify",
                    start_ns=ts_ns,
                    end_ns=ts_ns,
                    status="error",
                    parent_span_id=parent,
                    task_id=task_id,
                    tenant_id=tenant_id,
                    attrs=attrs,
                    source_name=source_name,
                    row_index=plan["row_index"],
                    seq_in_source=plan["seq"],
                )
                stats["used"] += 1
                continue

            if kind == "compensation.applied":
                attrs = {**self._flatten(fields, kind), **base}
                self.emit(
                    trace_id=trace_id,
                    kind="step",
                    source="gov",
                    key=f"{plan['chain']}:{task_id}:{plan['seq']}",
                    name="compensate",
                    start_ns=ts_ns,
                    end_ns=ts_ns,
                    parent_span_id=parent,
                    task_id=task_id,
                    tenant_id=tenant_id,
                    attrs=attrs,
                    source_name=source_name,
                    row_index=plan["row_index"],
                    seq_in_source=plan["seq"],
                )
                stats["used"] += 1
                continue

            if kind == "approval.requested":
                approval_id = str(fields.get("approval_id") or f"seq-{plan['seq']}")
                attrs = {**self._flatten(fields, kind), **base}
                attrs["approval_id"] = approval_id
                self.emit(
                    trace_id=trace_id,
                    kind="approval",
                    source="gov",
                    key=f"{plan['chain']}:{task_id}:approval:{approval_id}",
                    name="request",
                    start_ns=ts_ns,
                    end_ns=None,
                    status="pending",
                    parent_span_id=parent,
                    task_id=task_id,
                    tenant_id=tenant_id,
                    attrs=attrs,
                    source_name=source_name,
                    row_index=plan["row_index"],
                    seq_in_source=plan["seq"],
                )
                stats["used"] += 1
                continue

            if kind == "approval.resolved":
                approval_id = str(fields.get("approval_id") or f"seq-{plan['seq']}")
                attrs = {**self._flatten(fields, kind), **base}
                attrs["approval_id"] = approval_id
                self.emit(
                    trace_id=trace_id,
                    kind="approval",
                    source="gov",
                    key=f"{plan['chain']}:{task_id}:approval:{approval_id}",
                    name="request",
                    start_ns=None,
                    end_ns=ts_ns,
                    parent_span_id=parent,
                    task_id=task_id,
                    tenant_id=tenant_id,
                    attrs=attrs,
                    source_name=source_name,
                    row_index=plan["row_index"],
                    seq_in_source=plan["seq"],
                )
                stats["used"] += 1
                continue

            # -- 人审链 --------------------------------------------------
            name = {
                "review.submitted": "submit",
                "review.decided": "decision",
                "revision.created": "revision.created",
                "revision.restored": "revision.restored",
                "task.finalized": "finalized",
                # D2：越权定稿尝试 —— 与 `review.decided` 同构，只是 status=denied
                "finalize.denied": "finalize.denied",
            }.get(kind, kind)
            attrs = {**self._flatten(fields, kind), **base}
            if kind == "review.submitted":
                due_ns = iso_to_ns(fields.get("due_at"))
                attrs["sla_ms"] = (
                    round((due_ns - ts_ns) / 1_000_000, 3)
                    if (due_ns is not None and ts_ns is not None)
                    else None
                )
            revision = _as_int(fields.get("revision"))
            self.emit(
                trace_id=trace_id,
                kind="revision",
                source="gov",
                key=f"{plan['chain']}:{task_id}:{plan['seq']}",
                name=str(name),
                start_ns=ts_ns,
                end_ns=ts_ns,
                # 人审链其余 11 类仍是 ok；只有越权定稿被拒是 denied
                status="denied" if kind == "finalize.denied" else "ok",
                task_id=task_id,
                revision=revision,
                attrs=attrs,
                source_name=source_name,
                row_index=plan["row_index"],
                seq_in_source=plan["seq"],
            )
            request_id = fields.get("request_id")
            if request_id:
                self.request_owner.setdefault(
                    str(request_id),
                    {"task_id": task_id, "revision": revision, "audit_kind": kind},
                )
            stats["used"] += 1

        return stats

    def _index_tool_span(
        self,
        trace_id: str,
        task_id: str,
        tool: str,
        journal: Mapping[str, Any] | None,
        span_id: str,
    ) -> None:
        step = _as_int((journal or {}).get("step"))
        if step is not None:
            self.tool_index_step[(task_id, tool, step)] = span_id
        self.tool_index_plain.setdefault((task_id, tool), []).append(span_id)

    # -- trajectory（不新增 span，只补 attrs） ---------------------------
    def ingest_trajectory(self, path: str | Path) -> None:
        rows, bad = read_ndjson(path)
        used = 0
        skipped = 0
        for index, row in enumerate(rows):
            task_id = row.get("task_id")
            tool = row.get("tool")
            if not task_id or not tool:
                skipped += 1
                continue
            if row.get("kind") not in (None, "tool_call"):
                skipped += 1  # review 轨迹无对应 tool span（弱关联，不错配）
                continue
            step = _as_int(row.get("step"))
            span_id = self.tool_index_step.get((str(task_id), str(tool), step)) if step is not None else None
            if span_id is None:
                candidates = self.tool_index_plain.get((str(task_id), str(tool))) or []
                span_id = candidates[0] if len(candidates) == 1 else None
            if span_id is None:
                skipped += 1
                continue
            trace_id = self.trace_for(str(task_id))
            attrs = {
                "trajectory_joined": True,
                "traj_id": row.get("traj_id"),
                "side_effect": row.get("side_effect"),
                "attempt": _as_int(row.get("attempt")),
                "clearance": row.get("clearance"),
                "protocol": row.get("protocol"),
                "verdict": row.get("verdict"),
                "error_kind": row.get("error_kind"),
                "approval_id": row.get("approval_id"),
                "source_trace_id": row.get("trace_id"),
                "trajectory_latency_ms": _as_int(row.get("latency_ms")),
                "trajectory_keys": sorted(row.keys()),
            }
            self.store.upsert_span(
                span_id=span_id,
                trace_id=trace_id,
                kind="tool",
                name=str(tool),
                start_ns=None,
                end_ns=None,
                tenant_id=row.get("tenant_id"),
                attrs=attrs,
                source_ref={"source": "trajectory", "run_id": self.run_id, "row": index},
            )
            used += 1
        self._record(
            "trajectory", path, rows=len(rows), used=used, skipped=skipped, bad_lines=bad
        )

    # -- requests.jsonl → llm span --------------------------------------
    def ingest_requests(self, path: str | Path) -> None:
        rows, bad = read_ndjson(path)
        used = 0
        skipped = 0
        for index, row in enumerate(rows):
            request_id = row.get("request_id")
            if not request_id:
                skipped += 1
                continue
            owner = self.request_owner.get(str(request_id))
            task_id = owner["task_id"] if owner else None
            trace_id = self.trace_for(task_id)
            ts_ns = iso_to_ns(row.get("ts"))
            latency = _as_int(row.get("latency_ms"))
            start_ns = ts_ns - latency * 1_000_000 if (ts_ns is not None and latency) else None
            usage = row.get("usage") if isinstance(row.get("usage"), dict) else {}
            attrs: dict[str, Any] = {
                "request_id": str(request_id),
                "engine": row.get("engine"),
                "model": row.get("model"),
                "mock": row.get("mock"),
                "scenario": row.get("scenario"),
                "stage": row.get("stage"),
                "attempt": _as_int(row.get("attempt")),
                "ok": row.get("ok"),
                "latency_ms": latency,
                "usage": usage,
                "prompt_tokens": _as_int(usage.get("prompt_tokens")),
                "completion_tokens": _as_int(usage.get("completion_tokens")),
                "total_tokens": _as_int(usage.get("total_tokens")),
                "prompt_sha256": row.get("prompt_sha256"),
                "response_sha256": row.get("response_sha256"),
                "attribution": "revision.created.request_id" if owner else "unattributed",
            }
            if owner is None:
                attrs["unattributed"] = True
                self.unattributed_llm.append(str(request_id))
            status = "ok" if row.get("ok") is not False else "error"
            self.emit(
                trace_id=trace_id,
                kind="llm",
                source="llm",
                key=str(request_id),
                name="llm",
                start_ns=start_ns,
                end_ns=ts_ns,
                status=status,
                task_id=task_id,
                revision=owner["revision"] if owner else None,
                attrs=attrs,
                source_name="requests",
                row_index=index,
                seq_in_source=index,
            )
            used += 1
        self._record(
            "requests", path, rows=len(rows), used=used, skipped=skipped, bad_lines=bad
        )

    # -- events.ndjson（SSE 快照） --------------------------------------
    def ingest_events(self, path: str | Path) -> dict[str, int]:
        rows, bad = read_ndjson(path)
        usable: list[dict[str, Any]] = []
        skipped = 0
        for row in rows:
            data = row.get("data")
            if not isinstance(data, dict) or not data.get("kind"):
                skipped += 1  # `event: end` 之类无内容的收尾帧
                continue
            if not data.get("task_id") and row.get("task_id"):
                data = {**data, "task_id": row.get("task_id")}
            usable.append(data)
        stats = self.ingest_gov(
            usable, source_name="events", path=path, default_chain="control"
        )
        stats["rows"] = len(rows)
        stats["skipped"] = skipped + stats["skipped"]
        self._record(
            "events",
            path,
            rows=len(rows),
            used=stats["used"],
            skipped=stats["skipped"],
            bad_lines=bad,
        )
        return stats

    # -- http.ndjson ----------------------------------------------------
    def ingest_http(self, path: str | Path) -> None:
        rows, bad = read_ndjson(path)
        used = 0
        skipped = 0
        for index, row in enumerate(rows):
            method = row.get("method")
            path_value = row.get("path")
            if not method or not path_value:
                skipped += 1
                continue
            task_hint = row.get("task_hint")
            task_id = str(task_hint) if task_hint else None
            trace_id = self.trace_for(task_id)
            request_id = row.get("request_id")
            key = str(request_id) if request_id else f"{method} {path_value}#{index}"
            status_code = _as_int(row.get("status"))
            attrs: dict[str, Any] = {
                "method": method,
                "path": path_value,
                "status": status_code,
                "request_id": request_id,
                "task_hint": task_hint,
                "unattributed": task_id is None,
            }
            if task_id is None:
                self.unattributed_http.append(key)
                self.unattributed_http_paths.append(
                    {"method": method, "path": path_value, "request_id": request_id}
                )
            span_status = "error" if (status_code is not None and status_code >= 500) else "ok"
            self.emit(
                trace_id=trace_id,
                kind="http",
                source="http",
                key=key,
                name=f"{method} {path_value}",
                start_ns=_as_int(row.get("started_ns")),
                end_ns=_as_int(row.get("ended_ns")),
                status=span_status,
                task_id=task_id,
                attrs=attrs,
                source_name="http",
                row_index=index,
                seq_in_source=index,
            )
            used += 1
        self._record("http", path, rows=len(rows), used=used, skipped=skipped, bad_lines=bad)

    # -- DSH events / session -------------------------------------------
    @staticmethod
    def _dsh_task_id(path: str | Path) -> str | None:
        parent = Path(path).resolve().parent
        name = parent.name
        if name in ("dsh", "runtime"):
            return None
        return name

    def _meta_for(self, path: str | Path) -> dict[str, Any]:
        """读同目录 `meta.json`（D3 的会话元数据）；读不到返回 `{}`（不猜）。"""
        meta_path = Path(path).resolve().parent / "meta.json"
        key = str(meta_path)
        if key not in self._meta_cache:
            try:
                value = json.loads(meta_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                value = {}
            self._meta_cache[key] = value if isinstance(value, dict) else {}
        return self._meta_cache[key]

    def _resolve_dsh_task(
        self, path: str | Path, hint: str | None
    ) -> tuple[str | None, dict[str, Any]]:
        """DSH session → 业务 `task_id`（D4：跨 DSH 的树挂到同一棵）。

        优先 `meta.json` 的 `business_task_id`（D3 写下的确定性事实，**不是猜**）；
        读不到才退回目录名（D1 口径）。归属来源记进 `report.dsh_task_attribution`。
        """
        label = hint or self._dsh_task_id(path)
        meta = self._meta_for(path)
        business = meta.get("business_task_id")
        if business:
            task: str | None = str(business)
            source = "meta.json:business_task_id"
        elif label:
            task = str(label)
            source = "dir_name"
        else:
            task = None
            source = "unknown"
        self.dsh_task_attribution[str(label or Path(path).resolve().parent.name)] = {
            "task_id": task,
            "source": source,
            "session_id": meta.get("session_id"),
            "scenario": meta.get("scenario"),
            "stage": meta.get("stage"),
        }
        return task, meta

    def ingest_dsh_events(self, path: str | Path, task_id: str | None) -> None:
        rows, bad = read_ndjson(path)
        task, meta = self._resolve_dsh_task(path, task_id)
        label = Path(path).resolve().parent.name
        session_uuid: str | None = None
        if meta.get("session_id"):
            session_uuid = str(meta["session_id"])
        for row in rows:
            if row.get("type") == "session" and row.get("sessionId"):
                session_uuid = str(row["sessionId"])
        if not task:
            self._record(
                "dsh_events", path, rows=len(rows), used=0, skipped=len(rows), bad_lines=bad,
                extra={"note": "无法从路径推断 task_id（期望 <run>/dsh/<task_id>/events.jsonl）"},
            )
            return
        trace_id = self.trace_for(task)
        turn: int | None = None
        step: int | None = None
        used = 0
        skipped = 0
        for index, row in enumerate(rows):
            etype = row.get("type")
            if etype == "session":
                skipped += 1
                continue
            if etype == "status":
                if row.get("turn") is not None:
                    turn = _as_int(row.get("turn"))
                if row.get("step") is not None:
                    step = _as_int(row.get("step"))
                skipped += 1
                continue
            if etype == "tool_call":
                call_id = row.get("callId")
                if not call_id:
                    skipped += 1
                    continue
                raw_input = row.get("input") if isinstance(row.get("input"), dict) else {}
                dsh_param = (
                    raw_input.get("_dsh") if isinstance(raw_input.get("_dsh"), dict) else {}
                )
                mapped = map_tool(row.get("tool"))
                self.dsh_calls[(task, str(call_id))] = {
                    "task_id": task,
                    "call_id": str(call_id),
                    "tool": str(row.get("tool") or ""),
                    "gateway_tool": mapped[0] if mapped else None,
                    "tool_kind": mapped[1] if mapped else None,
                    "dsh_session_token": str(dsh_param.get("session_id") or "") or None,
                    "dsh_call_token": str(dsh_param.get("call_id") or "") or None,
                    "session_uuid": session_uuid,
                    "session_label": label,
                    "row": index,
                }
                self.dsh_task_by_call[str(call_id)] = task
                span_id = self.emit(
                    trace_id=trace_id,
                    kind="tool",
                    source="dsh-event",
                    key=str(call_id),
                    name=str(row.get("tool") or "tool"),
                    start_ns=None,
                    end_ns=None,
                    task_id=task,
                    attrs={
                        "call_id": str(call_id),
                        "dsh_side": True,
                        "dsh_session_id": session_uuid or row.get("sessionId"),
                        "turn": turn,
                        "step": step,
                        "input_digest": _digest(raw_input),
                        "status": row.get("status"),
                        "tool_name_mapped": mapped[0] if mapped else None,
                        "timestamps_note": "dsh --json 无时间戳（T4/E136）",
                    },
                    source_name="dsh_events",
                    row_index=index,
                    seq_in_source=index,
                )
                self.dsh_tool_by_call[(task, str(call_id))] = span_id
                used += 1
                continue
            if etype == "tool_result":
                call_id = row.get("callId")
                if not call_id:
                    skipped += 1
                    continue
                status = row.get("status")
                parsed = parse_json_object(row.get("result"))
                idem = None
                if isinstance(parsed, dict) and parsed.get("idempotency_key"):
                    idem = str(parsed["idempotency_key"])
                call = self.dsh_calls.get((task, str(call_id))) or {}
                self.dsh_results.append(
                    {
                        "task_id": task,
                        "call_id": str(call_id),
                        "tool": call.get("tool") or "",
                        "gateway_tool": call.get("gateway_tool"),
                        "tool_kind": call.get("tool_kind"),
                        "idempotency_key": idem,
                        "result_args_digest": (parsed or {}).get("args_digest")
                        if isinstance(parsed, dict)
                        else None,
                        "result_join_kind": (parsed or {}).get("join_kind")
                        if isinstance(parsed, dict)
                        else None,
                        "session_uuid": session_uuid or call.get("session_uuid"),
                        "session_label": label,
                        "row": index,
                    }
                )
                span_id = self.dsh_tool_by_call.get((task, str(call_id)))
                if span_id is None:
                    span_id = self.emit(
                        trace_id=trace_id,
                        kind="tool",
                        source="dsh-event",
                        key=str(call_id),
                        name="tool",
                        start_ns=None,
                        end_ns=None,
                        task_id=task,
                        attrs={
                            "call_id": str(call_id),
                            "dsh_side": True,
                            "orphan_result": True,
                            "status": status,
                        },
                        source_name="dsh_events",
                        row_index=index,
                        seq_in_source=index,
                    )
                    self.dsh_tool_by_call[(task, str(call_id))] = span_id
                self.store.upsert_span(
                    span_id=span_id,
                    trace_id=trace_id,
                    kind="tool",
                    name="tool",
                    start_ns=None,
                    end_ns=None,
                    status="error" if status not in (None, "completed") else "ok",
                    attrs={
                        "status": status,
                        # G5：**不落原文**。旧代码把 `str(result)[:200]` 直接写进
                        # `result_preview`，真实样本里带出过系统提示词正文、`answer_md`/
                        # `draft_md` 公文正文（1462 条 span 里 141 条命中）。
                        # 现在只留"形状 + 字符数 + 摘要"：审计员仍能看出返回了什么，
                        # 但正文不可能进日志库。需要还原原文时走证据文件（journal/events），
                        # 那里有独立的访问控制与审计。
                        "result_shape": describe_value(row.get("result")),
                        # 注意：**不**把 idempotency_key 写进 DSH 侧 tool span。
                        # 同一次调用在树上有两侧节点（网关 gov 侧 + DSH 侧），
                        # 两侧都带同一个幂等键会被 `duplicate_side_effects` 误判成
                        # "副作用重复执行"；幂等键只落在 obs_links（join 的主键）上。
                        "result_idempotency_key": idem,
                    },
                    source_ref={"source": "dsh_events", "run_id": self.run_id, "row": index},
                )
                used += 1
                continue
            skipped += 1  # text / final / 其它
        self._record(
            "dsh_events", path, rows=len(rows), used=used, skipped=skipped, bad_lines=bad
        )

    def ingest_dsh_session(self, path: str | Path, task_id: str | None) -> None:
        rows, bad = read_ndjson(path)
        task, _meta = self._resolve_dsh_task(path, task_id)
        label = Path(path).resolve().parent.name
        if not task:
            self._record(
                "dsh_session", path, rows=len(rows), used=0, skipped=len(rows), bad_lines=bad,
                extra={"note": "无法从路径推断 task_id"},
            )
            return
        trace_id = self.trace_for(task)
        used = 0
        skipped = 0
        current: dict[str, Any] | None = None
        for index, row in enumerate(rows):
            rtype = row.get("type")
            data = row.get("data") if isinstance(row.get("data"), dict) else {}
            seq = _as_int(row.get("seq")) or index
            # 同一业务 task 可能有多个 DSH 会话（initial + revise）：key 带会话目录名，
            # 否则两个会话的 step seq 会撞成同一个 span。
            key = f"{label}:{seq}"
            if rtype == "step/start":
                current = {
                    "key": key,
                    "seq": seq,
                    "turn": _as_int(data.get("turn")),
                    "step": _as_int(data.get("step")),
                    "provider": data.get("provider"),
                    "model": data.get("model"),
                }
                self.emit(
                    trace_id=trace_id,
                    kind="llm",
                    source="dsh-session",
                    key=key,
                    name="step",
                    start_ns=ms_to_ns(row.get("time")),
                    end_ns=None,
                    task_id=task,
                    attrs={
                        "turn": current["turn"],
                        "step": current["step"],
                        "provider": current["provider"],
                        "model": current["model"],
                        "source": "dsh-session",
                    },
                    source_name="dsh_session",
                    row_index=index,
                    seq_in_source=seq,
                )
                used += 1
                continue
            if rtype == "assistant/message" and current is not None:
                message = data.get("message") if isinstance(data.get("message"), dict) else {}
                usage = message.get("usage") if isinstance(message.get("usage"), dict) else {}
                span_id = make_span_id(trace_id, "llm", "dsh-session", current["key"])
                self.store.upsert_span(
                    span_id=span_id,
                    trace_id=trace_id,
                    kind="llm",
                    name="step",
                    start_ns=None,
                    end_ns=None,
                    attrs={
                        "model": message.get("model") or current["model"],
                        "provider": message.get("provider") or current["provider"],
                        "usage": usage,
                        "input_tokens": _as_int(usage.get("inputTokens")),
                        "output_tokens": _as_int(usage.get("outputTokens")),
                        "total_tokens": _as_int(usage.get("totalTokens")),
                    },
                    source_ref={"source": "dsh_session", "run_id": self.run_id, "row": index},
                )
                used += 1
                continue
            if rtype == "step/end" and current is not None:
                span_id = make_span_id(trace_id, "llm", "dsh-session", current["key"])
                self.store.upsert_span(
                    span_id=span_id,
                    trace_id=trace_id,
                    kind="llm",
                    name="step",
                    start_ns=None,
                    end_ns=ms_to_ns(row.get("time")),
                    attrs={"step_end_seq": seq},
                    source_ref={"source": "dsh_session", "run_id": self.run_id, "row": index},
                )
                used += 1
                current = None
                continue
            if rtype in ("tool/call", "tool/result"):
                message = data.get("message") if isinstance(data.get("message"), dict) else {}
                call_id = data.get("callId") or message.get("toolCallId")
                span_id = self.dsh_tool_by_call.get((task, str(call_id))) if call_id else None
                if span_id is None:
                    skipped += 1
                    continue
                field = "start_ns" if rtype == "tool/call" else "end_ns"
                if rtype == "tool/call" and ms_to_ns(row.get("time")) is not None:
                    # D4：heuristic 兜底可用的 DSH 侧时间（events.jsonl 本身没有时间戳）
                    self.dsh_call_time[str(call_id)] = int(ms_to_ns(row.get("time")))
                self.store.upsert_span(
                    span_id=span_id,
                    trace_id=trace_id,
                    kind="tool",
                    name=data.get("tool") or message.get("tool") or "tool",
                    start_ns=ms_to_ns(row.get("time")) if field == "start_ns" else None,
                    end_ns=ms_to_ns(row.get("time")) if field == "end_ns" else None,
                    attrs={
                        "time_source": "dsh-session",
                        f"{'start' if field == 'start_ns' else 'end'}_seq": seq,
                    },
                    source_ref={"source": "dsh_session", "run_id": self.run_id, "row": index},
                )
                used += 1
                continue
            skipped += 1
        self._record(
            "dsh_session", path, rows=len(rows), used=used, skipped=skipped, bad_lines=bad
        )

    # -- exec-audit / approval-audit / mcp-links ------------------------
    def ingest_exec_audit(self, path: str | Path) -> None:
        rows, bad = read_ndjson(path)
        used = 0
        skipped = 0
        for index, row in enumerate(rows):
            ts_ns = iso_to_ns(row.get("ts"))
            tool = row.get("tool")
            call_id = row.get("call_id")
            if not ts_ns or not tool:
                skipped += 1
                continue
            if call_id and row.get("session_id"):
                # D4：exec-audit 是唯一同时给出**真实** session UUID 与真实 callId 的来源
                self.exec_session_by_call[str(call_id)] = str(row["session_id"])
            task_id = (
                row.get("task_id")
                or row.get("task_hint")
                or (self.dsh_task_by_call.get(str(call_id)) if call_id else None)
            )
            trace_id = self.trace_for(str(task_id) if task_id else None)
            attrs = {
                "verdict": row.get("verdict"),
                "rule": row.get("rule"),
                "enforcement": row.get("enforcement"),
                "egress": row.get("egress"),
                "args_digest": row.get("args_digest"),
                "dsh_session_id": row.get("session_id"),
                "dsh_call_id": call_id,
                "tool": tool,
                "tool_name_mapped": (map_tool(tool) or (None, None))[0],
                "attribution": "dsh_call_id" if (task_id and not row.get("task_id")) else None,
                "unattributed": task_id is None,
            }
            self.emit(
                trace_id=trace_id,
                kind="phase",
                source="exec-audit",
                key=f"{call_id or ''}:{row.get('ts')}",
                name="l1.decide",
                start_ns=ts_ns,
                end_ns=ts_ns,
                task_id=str(task_id) if task_id else None,
                attrs=attrs,
                source_name="exec_audit",
                row_index=index,
                seq_in_source=index,
            )
            used += 1
        self._record(
            "exec_audit", path, rows=len(rows), used=used, skipped=skipped, bad_lines=bad
        )

    def ingest_approval_audit(self, path: str | Path) -> None:
        rows, bad = read_ndjson(path)
        used = 0
        skipped = 0
        for index, row in enumerate(rows):
            ts_ns = iso_to_ns(row.get("ts") or row.get("decided_at"))
            if ts_ns is None:
                skipped += 1
                continue
            task_id = row.get("task_id") or row.get("task_hint")
            trace_id = self.trace_for(str(task_id) if task_id else None)
            ident = row.get("approval_id") or row.get("call_id") or row.get("request_id") or index
            attrs = {
                "resolution": row.get("resolution") or row.get("status"),
                "reason": row.get("reason"),
                "approval_id": row.get("approval_id"),
                "approver": row.get("approver"),
                "dsh_call_id": row.get("call_id"),
                "unattributed": task_id is None,
            }
            self.emit(
                trace_id=trace_id,
                kind="approval",
                source="approval-audit",
                key=f"{ident}:{row.get('ts') or row.get('decided_at')}",
                name="l2",
                start_ns=ts_ns,
                end_ns=ts_ns,
                task_id=str(task_id) if task_id else None,
                attrs=attrs,
                source_name="approval_audit",
                row_index=index,
                seq_in_source=index,
            )
            used += 1
        self._record(
            "approval_audit", path, rows=len(rows), used=used, skipped=skipped, bad_lines=bad
        )

    def ingest_mcp_links(self, path: str | Path) -> None:
        """**只收集**行，不写 `obs_links`：join 由 `resolve_links()` 统一裁决。

        D3 的真实 `mcp-links.ndjson` 没有 `gateway_call_id`（那是网关侧编号，MCP 拿不到），
        所以 D1 的"缺 `gateway_call_id` 就 skipped"会把 14 行全部丢掉。这里改成保留整行。
        """
        rows, bad = read_ndjson(path)
        used = 0
        skipped = 0
        for index, row in enumerate(rows):
            tool = row.get("tool")
            if not tool:
                skipped += 1
                continue
            self.mcp_link_rows.append({**row, "_row": index, "_file": str(path)})
            used += 1
        self._record(
            "mcp_links", path, rows=len(rows), used=used, skipped=skipped, bad_lines=bad
        )

    # -- D4：join 裁决 ---------------------------------------------------
    def _link_evidence_base(self, row: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "link_ts": row.get("ts"),
            "http_request_id": row.get("http_request_id"),
            "http_status": row.get("http_status"),
            "link_join_kind": row.get("join_kind"),
            "link_row": row.get("_row"),
            "link_file": row.get("_file"),
        }

    @staticmethod
    def _link_slot(tool: Any, idem: Any, fallback: Any) -> str:
        """unmatched / not_dsh_origin 行的确定性主键（没有网关 call_id 时用）。"""
        return f"{tool}@{(idem or fallback or '-')}"

    def _journal_candidates(
        self,
        *,
        gateway_tool: str,
        idempotency_key: str | None,
        claimed: set[tuple[str, str]],
    ) -> list[dict[str, Any]]:
        """按 (工具名, idempotency_key) 找 journal 行；只返回**未被占用**的。"""
        out: list[dict[str, Any]] = []
        for row in self.journal_rows:
            if (row["task_id"], row["gateway_call_id"]) in claimed:
                continue
            if row["tool"] != gateway_tool:
                continue
            if idempotency_key is None or row["idempotency_key"] != idempotency_key:
                continue
            out.append(row)
        return out

    def _pick_dsh_call(
        self,
        *,
        gateway_tool: str | None,
        idempotency_key: str | None,
        session_token: str | None,
        call_token: str | None,
        task_id: str | None,
    ) -> tuple[dict[str, Any] | None, str | None, list[str]]:
        """从 DSH 侧找真实 callId：优先 idempotency_key（精确），其次 `_dsh` 令牌（精确）。

        注意：`_dsh{session_id, call_id}` 是**驱动方按"一步"发下去的令牌**，同一步里的多个
        工具（write / validate / submit）共用同一对令牌，所以令牌必须**叠加工具名映射**才能
        唯一确定一次调用（否则 `biz.draft.write` 会匹配到同一步的 3 个调用 = ambiguous）。

        返回 `(call, reason_if_none, 命中的精确键列表)`。
        """
        by_call: dict[str, dict[str, Any]] = {}
        used_keys: list[str] = []
        if idempotency_key and gateway_tool:
            for res in self.dsh_results:
                if (
                    res["idempotency_key"] == idempotency_key
                    and res["gateway_tool"] == gateway_tool
                ):
                    call = self.dsh_calls.get((res["task_id"], res["call_id"]))
                    if call is not None:
                        by_call[call["call_id"]] = call
                        used_keys.append("idempotency_key")
        if session_token and call_token:
            for call in self.dsh_calls.values():
                if (
                    call["dsh_session_token"] == session_token
                    and call["dsh_call_token"] == call_token
                ):
                    if gateway_tool and call["gateway_tool"] != gateway_tool:
                        continue
                    by_call[call["call_id"]] = call
                    used_keys.append("dsh_param")
        candidates = list(by_call.values())
        if task_id:
            same_task = [call for call in candidates if call["task_id"] == task_id]
            if same_task:
                candidates = same_task
        if len(candidates) == 1:
            return candidates[0], None, used_keys
        if len(candidates) > 1:
            return None, "ambiguous", sorted(call["call_id"] for call in candidates)
        return None, None, used_keys

    def _session_for_call(
        self, call_id: str | None, fallback: str | None = None
    ) -> tuple[str | None, str]:
        """`dsh_session_id` 的填法：exec-audit 真实 UUID > events 的 sessionId > 驱动令牌。"""
        if call_id:
            real = self.exec_session_by_call.get(call_id)
            if real:
                return real, "exec_audit"
            for call in self.dsh_calls.values():
                if call["call_id"] == call_id and call.get("session_uuid"):
                    return str(call["session_uuid"]), "dsh_events"
        if fallback:
            return str(fallback), "driver_token"
        return None, "none"

    def _heuristic_match(
        self,
        *,
        gateway_tool: str,
        when_ns: int | None,
        claimed: set[tuple[str, str]],
        task_id: str | None,
        trace_id: str | None,
    ) -> tuple[dict[str, Any] | None, str | None, dict[str, Any]]:
        """时间窗兜底：同工具 +（同 task 或同 trace）+ `|Δt| <= 2s`。

        多个候选时取**唯一最小** |Δt|；并列最小 → `ambiguous`（不猜）。
        注意：Δt 带符号记录（`delta_ms` 可正可负），**不取绝对值来伪造顺序**。
        """
        if when_ns is None:
            return None, "no_journal_row", {}
        scored: list[tuple[int, dict[str, Any]]] = []
        for row in self.journal_rows:
            if (row["task_id"], row["gateway_call_id"]) in claimed:
                continue
            if row["tool"] != gateway_tool:
                continue
            if row["start_ns"] is None:
                continue
            if task_id and row["task_id"] != task_id:
                continue
            if not task_id and trace_id and row["trace_id"] != trace_id:
                continue
            delta = int(when_ns) - int(row["start_ns"])
            if abs(delta) <= HEURISTIC_WINDOW_NS:
                scored.append((delta, row))
        if not scored:
            return None, "no_journal_row", {"window_ms": HEURISTIC_WINDOW_NS / 1_000_000}
        scored.sort(key=lambda item: (abs(item[0]), item[1]["gateway_call_id"]))
        best_abs = abs(scored[0][0])
        ties = [item for item in scored if abs(item[0]) == best_abs]
        evidence = {
            "window_ms": HEURISTIC_WINDOW_NS / 1_000_000,
            "link_ts_ns": int(when_ns),
            "delta_ms": round(scored[0][0] / 1_000_000, 3),
            "delta_ns": int(scored[0][0]),
            "candidates": [
                {
                    "gateway_call_id": item[1]["gateway_call_id"],
                    "delta_ms": round(item[0] / 1_000_000, 3),
                }
                for item in scored
            ],
        }
        if len(ties) > 1:
            evidence["reason"] = "ambiguous"
            return None, "ambiguous", evidence
        return scored[0][1], None, evidence

    def resolve_links(self) -> dict[str, Any]:
        """D4：把 DSH / 网关两侧的调用裁决成 `obs_links` 的行（幂等、确定性）。

        裁决顺序（只认能证明的，见 `obs/README.md` §13）：

        1. `exact` / `idempotency_key`：`(工具映射, idempotency_key)` 命中 journal；
        2. `exact` / `dsh_param`：DSH 写工具入参里带完整 `_dsh{session_id, call_id}`
           且能落到 journal —— 两条都成立时 `join_method="dsh_param+idempotency_key"`；
        3. `heuristic` / `time_window`：只剩 ±2s 窗口；
        4. `unmatched`：以上都不成立 → 落行 + 进 `gaps`（不丢弃、不静默）；
        5. `readonly`：只读工具不产 journal、**不写 links 行**，只计数；
        6. `not_dsh_origin`：`scenario.write_artifact` 这类无 DSH 来源的网关写，落行但不进分母。
        """
        gaps: list[dict[str, Any]] = []
        by_join_kind: dict[str, int] = {kind: 0 for kind in LINK_KINDS}
        by_join_method: dict[str, int] = {}
        claimed: set[tuple[str, str]] = set()
        covered_dsh: set[str] = set()
        written: list[tuple[str, str]] = []
        write_calls: set[str] = set()
        matched_dsh: set[str] = set()
        #: 分母只数 **DSH 侧**的写调用；网关侧孤儿（no_dsh_event）另计，见 report
        dsh_unmatched = 0
        journal_only_unmatched = 0

        # 写工具全集：DSH 侧（真实 callId）∪ link 行（每个 link 行都来自一次写工具调用）
        for call in self.dsh_calls.values():
            if call["tool_kind"] == "write":
                write_calls.add(call["call_id"])

        def bump(table: dict[str, int], key: str | None) -> None:
            name = key or "none"
            table[name] = table.get(name, 0) + 1

        def record(
            *,
            trace_id: str,
            gateway_call_id: str,
            join_kind: str,
            join_method: str | None,
            tool: str | None,
            idem: str | None,
            dsh_call_id: str | None,
            dsh_session_id: str | None,
            args_digest: str | None,
            evidence: dict[str, Any],
        ) -> None:
            nonlocal dsh_unmatched, journal_only_unmatched
            payload = dict(evidence)
            payload.setdefault("tool", tool)
            payload.setdefault("idempotency_key", idem)
            self.store.upsert_link(
                trace_id=str(trace_id),
                gateway_call_id=str(gateway_call_id),
                dsh_session_id=dsh_session_id,
                dsh_call_id=dsh_call_id,
                args_digest=args_digest,
                join_kind=join_kind,
                join_method=join_method,
                evidence=payload,
            )
            by_join_kind[join_kind] = by_join_kind.get(join_kind, 0) + 1
            bump(by_join_method, join_method if join_kind != "unmatched" else "none")
            written.append((str(trace_id), str(gateway_call_id)))
            if join_kind == "unmatched":
                # 分母口径：只有 **DSH 侧**的写调用参与；网关侧孤儿（no_dsh_event）另计
                if payload.get("source") == "journal":
                    journal_only_unmatched += 1
                else:
                    dsh_unmatched += 1

        # ---- 1) mcp-links 行：一次写工具调用一行 ------------------------
        for row in self.mcp_link_rows:
            raw_tool = str(row.get("tool") or "")
            mapped = map_tool(raw_tool)
            idem = str(row["idempotency_key"]) if row.get("idempotency_key") else None
            session_token = row.get("dsh_session_id")
            call_token = row.get("dsh_call_id")
            task_hint = row.get("task_id") or row.get("task_hint")
            evidence = self._link_evidence_base(row)
            evidence["dsh_param"] = "unpaired"
            if mapped is not None and session_token and call_token:
                evidence["dsh_param"] = "present"

            if mapped is None:
                # 不猜：未知工具名不落成 write/unmatched 之外的任何东西
                slot = self._link_slot(raw_tool, idem, row.get("ts"))
                trace_id = self.trace_for(str(task_hint) if task_hint else None)
                record(
                    trace_id=trace_id,
                    gateway_call_id=f"unmatched:{slot}",
                    join_kind="unmatched",
                    join_method=None,
                    tool=raw_tool,
                    idem=idem,
                    dsh_call_id=call_token,
                    dsh_session_id=session_token,
                    args_digest=row.get("args_digest"),
                    evidence={**evidence, "reason": "tool_map_missing"},
                )
                gaps.append(
                    {
                        "reason": "tool_map_missing",
                        "tool": raw_tool,
                        "trace_id": trace_id,
                        "gateway_call_id": None,
                        "dsh_call_id": call_token,
                    }
                )
                continue

            gateway_tool, kind = mapped
            if kind == "readonly":
                # 只读工具不产 journal：有 link 行也只是记录，不进分母
                trace_id = self.trace_for(str(task_hint) if task_hint else None)
                by_join_kind["readonly"] = by_join_kind.get("readonly", 0) + 1
                bump(by_join_method, None)
                continue

            call, dsh_reason, methods = self._pick_dsh_call(
                gateway_tool=gateway_tool,
                idempotency_key=idem,
                session_token=session_token,
                call_token=call_token,
                task_id=str(task_hint) if task_hint else None,
            )
            evidence["dsh_param"] = (
                "verified" if "dsh_param" in methods else evidence["dsh_param"]
            )
            if call is not None:
                covered_dsh.add(call["call_id"])

            journal = None
            explicit_gw = row.get("gateway_call_id") or row.get("gatewayCallId")
            if explicit_gw:
                for item in self.journal_rows:
                    if item["gateway_call_id"] == str(explicit_gw):
                        journal = item
                        break
            if journal is None and idem:
                candidates = self._journal_candidates(
                    gateway_tool=gateway_tool, idempotency_key=idem, claimed=claimed
                )
                if len(candidates) == 1:
                    journal = candidates[0]
                elif len(candidates) > 1:
                    trace_id = self.trace_for(str(task_hint) if task_hint else None)
                    record(
                        trace_id=trace_id,
                        gateway_call_id=f"unmatched:{self._link_slot(raw_tool, idem, row.get('ts'))}",
                        join_kind="unmatched",
                        join_method=None,
                        tool=gateway_tool,
                        idem=idem,
                        dsh_call_id=call["call_id"] if call else call_token,
                        dsh_session_id=session_token,
                        args_digest=row.get("args_digest"),
                        evidence={
                            **evidence,
                            "reason": "ambiguous",
                            "candidates": [item["gateway_call_id"] for item in candidates],
                        },
                    )
                    gaps.append(
                        {
                            "reason": "ambiguous",
                            "tool": gateway_tool,
                            "trace_id": trace_id,
                            "gateway_call_id": None,
                            "dsh_call_id": call["call_id"] if call else call_token,
                        }
                    )
                    continue

            if journal is not None:
                delta = None
                if row.get("ts"):
                    link_ns = iso_to_ns(row.get("ts"))
                    if link_ns is not None and journal["start_ns"] is not None:
                        delta = round((link_ns - int(journal["start_ns"])) / 1_000_000, 3)
                exact_methods: list[str] = []
                # 顺序按任务书 §1：`dsh_param+idempotency_key`（两条都成立时的写法）
                if "dsh_param" in methods:
                    exact_methods.append("dsh_param")
                if idem and journal["idempotency_key"] == idem:
                    exact_methods.append("idempotency_key")
                if not exact_methods and explicit_gw:
                    exact_methods.append("gateway_call_id")
                join_method = "+".join(exact_methods) if exact_methods else "gateway_call_id"
                dsh_call_id = call["call_id"] if call else None
                session_id, session_source = self._session_for_call(
                    dsh_call_id, fallback=session_token
                )
                journal_span = self.journal_index.get(
                    (journal["task_id"], journal["gateway_call_id"])
                )
                if journal_span is not None and journal_span.get("span_id"):
                    # 树上的 step 节点：把 link 挂到同一 call 的 step（父子边不新增 span）
                    evidence["step_span_id"] = journal_span["span_id"]
                claimed.add((journal["task_id"], journal["gateway_call_id"]))
                if dsh_call_id:
                    matched_dsh.add(dsh_call_id)
                record(
                    trace_id=journal["trace_id"],
                    gateway_call_id=journal["gateway_call_id"],
                    join_kind="exact",
                    join_method=join_method,
                    tool=journal["tool"],
                    idem=journal["idempotency_key"] or idem,
                    dsh_call_id=dsh_call_id,
                    dsh_session_id=session_id,
                    args_digest=journal["args_digest"],
                    evidence={
                        **evidence,
                        "source": "mcp_links",
                        "join_methods": exact_methods,
                        "dsh_session_source": session_source,
                        "journal_task_id": journal["task_id"],
                        "journal_trace_id": journal["trace_id"],
                        "journal_args_digest": journal["args_digest"],
                        "link_args_digest": row.get("args_digest"),
                        "args_digest_mismatch": bool(
                            row.get("args_digest")
                            and journal["args_digest"]
                            and row.get("args_digest") != journal["args_digest"]
                        ),
                        "delta_ms": delta,
                        "dsh_call_ambiguous": dsh_reason == "ambiguous",
                    },
                )
                continue

            # ---- 3) heuristic：只剩时间窗 ---------------------------------
            when_ns = iso_to_ns(row.get("ts")) if row.get("ts") else None
            hit, reason, heur_ev = self._heuristic_match(
                gateway_tool=gateway_tool,
                when_ns=when_ns,
                claimed=claimed,
                task_id=str(task_hint) if task_hint else None,
                trace_id=None,
            )
            if hit is not None:
                dsh_call_id = call["call_id"] if call else None
                session_id, session_source = self._session_for_call(
                    dsh_call_id, fallback=session_token
                )
                claimed.add((hit["task_id"], hit["gateway_call_id"]))
                if dsh_call_id:
                    matched_dsh.add(dsh_call_id)
                record(
                    trace_id=hit["trace_id"],
                    gateway_call_id=hit["gateway_call_id"],
                    join_kind="heuristic",
                    join_method="time_window",
                    tool=hit["tool"],
                    idem=hit["idempotency_key"] or idem,
                    dsh_call_id=dsh_call_id,
                    dsh_session_id=session_id,
                    args_digest=hit["args_digest"],
                    evidence={
                        **evidence,
                        "source": "mcp_links",
                        "dsh_session_source": session_source,
                        "journal_task_id": hit["task_id"],
                        "link_args_digest": row.get("args_digest"),
                        **heur_ev,
                    },
                )
                continue

            # ---- 4) unmatched：不丢弃、不静默 -----------------------------
            trace_id = self.trace_for(str(task_hint) if task_hint else None)
            dsh_call_id = call["call_id"] if call else call_token
            session_id, session_source = self._session_for_call(
                call["call_id"] if call else None, fallback=session_token
            )
            final_reason = reason or "no_journal_row"
            record(
                trace_id=trace_id,
                gateway_call_id=f"unmatched:{self._link_slot(raw_tool, idem, row.get('ts'))}",
                join_kind="unmatched",
                join_method=None,
                tool=gateway_tool,
                idem=idem,
                dsh_call_id=dsh_call_id,
                dsh_session_id=session_id,
                args_digest=row.get("args_digest"),
                evidence={
                    **evidence,
                    "source": "mcp_links",
                    "reason": final_reason,
                    "dsh_session_source": session_source,
                    **heur_ev,
                },
            )
            gaps.append(
                {
                    "reason": final_reason,
                    "tool": gateway_tool,
                    "trace_id": trace_id,
                    "gateway_call_id": None,
                    "dsh_call_id": dsh_call_id,
                }
            )

        # ---- 5) 没有 link 行的 DSH 写调用：从 DSH 侧补 ---------------
        for (task, call_id), call in sorted(self.dsh_calls.items()):
            if call["tool_kind"] != "write" or call_id in covered_dsh:
                continue
            mapped = map_tool(call["tool"])
            gateway_tool = mapped[0] if mapped else call["tool"]
            idem = None
            for res in self.dsh_results:
                if res["call_id"] == call_id and res["idempotency_key"]:
                    idem = res["idempotency_key"]
                    break
            session_id, session_source = self._session_for_call(call_id)
            if mapped is None:
                trace_id = self.trace_for(task)
                record(
                    trace_id=trace_id,
                    gateway_call_id=f"unmatched:dsh:{call_id}",
                    join_kind="unmatched",
                    join_method=None,
                    tool=call["tool"],
                    idem=idem,
                    dsh_call_id=call_id,
                    dsh_session_id=session_id,
                    args_digest=None,
                    evidence={
                        "source": "dsh_events",
                        "reason": "tool_map_missing",
                        "session_label": call["session_label"],
                        "dsh_session_source": session_source,
                    },
                )
                gaps.append(
                    {
                        "reason": "tool_map_missing",
                        "tool": call["tool"],
                        "trace_id": trace_id,
                        "gateway_call_id": None,
                        "dsh_call_id": call_id,
                    }
                )
                continue

            candidates = (
                self._journal_candidates(
                    gateway_tool=gateway_tool, idempotency_key=idem, claimed=claimed
                )
                if idem
                else []
            )
            if len(candidates) == 1:
                journal = candidates[0]
                claimed.add((journal["task_id"], journal["gateway_call_id"]))
                matched_dsh.add(call_id)
                record(
                    trace_id=journal["trace_id"],
                    gateway_call_id=journal["gateway_call_id"],
                    join_kind="exact",
                    join_method="idempotency_key",
                    tool=journal["tool"],
                    idem=journal["idempotency_key"],
                    dsh_call_id=call_id,
                    dsh_session_id=session_id,
                    args_digest=journal["args_digest"],
                    evidence={
                        "source": "dsh_events",
                        "join_methods": ["idempotency_key"],
                        "dsh_session_source": session_source,
                        "session_label": call["session_label"],
                        "journal_task_id": journal["task_id"],
                        "journal_args_digest": journal["args_digest"],
                    },
                )
                continue

            # DSH 侧没有 link 行、也没有可配 journal：尝试时间窗（session 时间）
            when_ns = self._dsh_call_time_ns(call_id)
            hit, reason, heur_ev = self._heuristic_match(
                gateway_tool=gateway_tool,
                when_ns=when_ns,
                claimed=claimed,
                task_id=task,
                trace_id=None,
            )
            if hit is not None:
                claimed.add((hit["task_id"], hit["gateway_call_id"]))
                matched_dsh.add(call_id)
                record(
                    trace_id=hit["trace_id"],
                    gateway_call_id=hit["gateway_call_id"],
                    join_kind="heuristic",
                    join_method="time_window",
                    tool=hit["tool"],
                    idem=hit["idempotency_key"] or idem,
                    dsh_call_id=call_id,
                    dsh_session_id=session_id,
                    args_digest=hit["args_digest"],
                    evidence={
                        "source": "dsh_events",
                        "session_label": call["session_label"],
                        "dsh_session_source": session_source,
                        "journal_task_id": hit["task_id"],
                        **heur_ev,
                    },
                )
                continue
            trace_id = self.trace_for(task)
            final_reason = reason or "no_journal_row"
            record(
                trace_id=trace_id,
                gateway_call_id=f"unmatched:dsh:{call_id}",
                join_kind="unmatched",
                join_method=None,
                tool=gateway_tool,
                idem=idem,
                dsh_call_id=call_id,
                dsh_session_id=session_id,
                args_digest=None,
                evidence={
                    "source": "dsh_events",
                    "session_label": call["session_label"],
                    "dsh_session_source": session_source,
                    "reason": final_reason,
                    **heur_ev,
                },
            )
            gaps.append(
                {
                    "reason": final_reason,
                    "tool": gateway_tool,
                    "trace_id": trace_id,
                    "gateway_call_id": None,
                    "dsh_call_id": call_id,
                }
            )

        # ---- 6) 只剩网关侧的 journal 行 -------------------------------
        for row in self.journal_rows:
            if (row["task_id"], row["gateway_call_id"]) in claimed:
                continue
            mapped = map_tool(row["tool"])
            if mapped is None or row["tool"] in NOT_DSH_TOOLS:
                # 计数由 record() 统一做（不要在这里再 +1，否则重复计数）
                record(
                    trace_id=row["trace_id"],
                    gateway_call_id=row["gateway_call_id"],
                    join_kind="not_dsh_origin",
                    join_method=None,
                    tool=row["tool"],
                    idem=row["idempotency_key"],
                    dsh_call_id=None,
                    dsh_session_id=None,
                    args_digest=row["args_digest"],
                    evidence={
                        "source": "journal",
                        "reason": "no_dsh_counterpart",
                        "journal_task_id": row["task_id"],
                        "journal_args_digest": row["args_digest"],
                    },
                )
                continue
            # 已知 DSH 写工具、却没有任何 DSH 调用 → 这是真 gap
            record(
                trace_id=row["trace_id"],
                gateway_call_id=row["gateway_call_id"],
                join_kind="unmatched",
                join_method=None,
                tool=row["tool"],
                idem=row["idempotency_key"],
                dsh_call_id=None,
                dsh_session_id=None,
                args_digest=row["args_digest"],
                evidence={
                    "source": "journal",
                    "reason": "no_dsh_event",
                    "journal_task_id": row["task_id"],
                    "journal_args_digest": row["args_digest"],
                },
            )
            gaps.append(
                {
                    "reason": "no_dsh_event",
                    "tool": row["tool"],
                    "trace_id": row["trace_id"],
                    "gateway_call_id": row["gateway_call_id"],
                    "dsh_call_id": None,
                }
            )

        # ---- 7) 计数：readonly / 分母 / unmapped ----------------------
        readonly_calls = [
            call["call_id"]
            for call in self.dsh_calls.values()
            if call["tool_kind"] == "readonly"
        ]
        # 累加而不是覆盖：只读工具原则上没有 link 行，但真出现了也不能把计数抹掉
        by_join_kind["readonly"] = by_join_kind.get("readonly", 0) + len(readonly_calls)
        unmapped = sorted({str(call) for call in write_calls} - matched_dsh)
        denominator = by_join_kind["exact"] + by_join_kind["heuristic"] + dsh_unmatched
        report = {
            "total": len(written),
            "unique_rows": len(set(written)),
            "by_join_kind": dict(sorted(by_join_kind.items())),
            "by_join_method": dict(sorted(by_join_method.items())),
            "denominator": denominator,
            "exact_ratio": (round(by_join_kind["exact"] / denominator, 4) if denominator else None),
            "heuristic_ratio": (
                round(by_join_kind["heuristic"] / denominator, 4) if denominator else None
            ),
            "unmatched": by_join_kind["unmatched"],
            "dsh_unmatched": dsh_unmatched,
            "journal_only_unmatched": journal_only_unmatched,
            "not_dsh_origin": by_join_kind["not_dsh_origin"],
            "readonly": by_join_kind["readonly"],
            "readonly_call_ids": sorted(readonly_calls),
            "write_calls": len(write_calls),
            "unmapped_dsh_call_id": len(unmapped),
            "unmapped_call_ids": unmapped,
            "gaps": gaps,
            "note": (
                "分母＝DSH 侧写调用（exact + heuristic + DSH 侧 unmatched）；"
                "网关侧孤儿 unmatched（evidence.source=journal, reason=no_dsh_event）不占分母，"
                "但仍落行、仍进 gaps。"
            ),
        }
        self.link_report = report
        return report

    def _dsh_call_time_ns(self, call_id: str) -> int | None:
        """DSH session 里 `tool/call` 的 epoch ns（没有 session 证据就是 None）。"""
        return self.dsh_call_time.get(call_id)

    # -- 合成 task span -------------------------------------------------
    def synthesize_task_spans(self) -> None:
        for trace_id in sorted(self.traces):
            task_id = self.traces.get(trace_id)
            if not task_id:
                continue
            children = [
                span
                for span in self.store.spans(trace_id=trace_id)
                if span["kind"] != "task"
            ]
            if not children:
                continue
            starts = [int(span["start_ns"]) for span in children if span["start_ns"] is not None]
            ends = [int(span["end_ns"]) for span in children if span["end_ns"] is not None]
            start_ns = min(starts) if starts else None
            end_ns = max(ends) if ends else None
            if any(span["status"] == "error" for span in children):
                status = "error"
            elif any(span["status"] == "invalid" for span in children):
                status = "invalid"
            else:
                status = "ok"
            span_id = make_span_id(trace_id, "task", "synthetic", str(task_id))
            self.store.upsert_span(
                span_id=span_id,
                trace_id=trace_id,
                kind="task",
                name=str(task_id),
                start_ns=start_ns,
                end_ns=end_ns,
                status=status,
                task_id=str(task_id),
                attrs={
                    "synthetic": True,
                    "task_id": str(task_id),
                    "child_spans": len(children),
                    "duration_available": start_ns is not None and end_ns is not None,
                    "evidence_source": "synthetic",
                },
                source_ref={"source": "synthetic", "run_id": self.run_id},
            )

    # -- 编排 -----------------------------------------------------------
    @staticmethod
    def _looks_like_sse_snapshot(path: str | Path) -> bool:
        """区分 `--events` 的两种语义：SSE 快照（含 data/event）vs DSH --json 事件流。"""
        rows, _bad = read_ndjson(path)
        if not rows:
            return False
        first = rows[0]
        return "data" in first and "event" in first

    def _record_chain_files(
        self, audit_path: Path | None, review_path: Path | None, review_in_audit: list[Any]
    ) -> None:
        """记录可用于 `verify_chain` 的**单链**文件（供 `scripts/check_obs.py` 只读校验）。

        `runtime/audit.jsonl` / `runtime/review_audit.jsonl` 是单链文件的规范位置；
        根目录的 `audit.ndjson` 是合并视图（seq 交错），**不能**拿去做链校验。
        """
        control: list[str] = []
        review: list[str] = []
        if self.run_dir is not None:
            for relative in ("runtime/audit.jsonl", "runtime/audit.ndjson"):
                candidate = self.run_dir / relative
                if candidate.is_file():
                    control.append(str(candidate))
                    break
            for relative in ("runtime/review_audit.jsonl", "review_audit.jsonl"):
                candidate = self.run_dir / relative
                if candidate.is_file():
                    review.append(str(candidate))
                    break
            if not control and audit_path is not None and not review_in_audit:
                control.append(str(audit_path))
        else:
            if audit_path is not None and not review_in_audit:
                control.append(str(audit_path))
            if review_path is not None:
                review.append(str(review_path))
        self.chain_files["control"] = control
        self.chain_files["review"] = review

    def run(self, args: argparse.Namespace) -> dict[str, Any]:
        run_dir = self.run_dir
        explicit = {
            "audit": args.audit,
            "review_audit": args.review_audit,
            "trajectory": args.trajectory,
            "requests": args.requests,
            "journal": args.journal,
            "http": args.http,
            "exec_audit": args.exec_audit,
            "approval_audit": args.approval_audit,
            "mcp_links": args.mcp_links,
        }

        def discover(name: str) -> Path | None:
            value = explicit.get(name)
            if value:
                return Path(value)
            if run_dir is None:
                return None
            for relative in DISCOVERY.get(name, ()):
                candidate = run_dir / relative
                if candidate.is_file():
                    return candidate
            return None

        audit_path = discover("audit")
        review_path = discover("review_audit")
        if review_path is not None and audit_path is not None:
            if review_path.resolve() == audit_path.resolve():
                review_path = None

        # 1) journal 先入（gov 的 tool span 要补 args_digest/step）
        journal_path = discover("journal")
        if journal_path is not None:
            self.ingest_journal(journal_path)

        # 2) 审计：控制链 + 人审链
        review_in_audit: list[dict[str, Any]] = []
        if audit_path is not None:
            audit_rows, audit_bad = read_ndjson(audit_path)
            control = [row for row in audit_rows if (row.get("chain") or "control") == "control"]
            review_in_audit = [row for row in audit_rows if row.get("chain") == "review"]
            stats = self.ingest_gov(
                control, source_name="audit", path=audit_path, default_chain="control"
            )
            self._record(
                "audit",
                audit_path,
                rows=len(audit_rows),
                used=stats["used"] + (len(review_in_audit) if review_path is None else 0),
                skipped=stats["skipped"],
                bad_lines=audit_bad,
                extra={
                    "control_rows": len(control),
                    "review_rows_in_audit": len(review_in_audit),
                },
            )

        if review_path is not None:
            review_rows, review_bad = read_ndjson(review_path)
            stats = self.ingest_gov(
                review_rows, source_name="review_audit", path=review_path, default_chain="review"
            )
            self._record(
                "review_audit",
                review_path,
                rows=len(review_rows),
                used=stats["used"],
                skipped=stats["skipped"],
                bad_lines=review_bad,
            )
        elif review_in_audit and audit_path is not None:
            stats = self.ingest_gov(
                review_in_audit,
                source_name="audit",
                path=audit_path,
                default_chain="review",
            )
            self.review_split_from_audit = True
            self.sources["review_audit"] = {
                "path": str(audit_path),
                "rows": len(review_in_audit),
                "used": stats["used"],
                "skipped": stats["skipped"],
                "split_from_audit": True,
            }
        self._record_chain_files(audit_path, review_path, review_in_audit)

        # 3) trajectory 只补 tool span 的 attrs
        trajectory_path = discover("trajectory")
        if trajectory_path is not None:
            self.ingest_trajectory(trajectory_path)

        # 4) requests.jsonl → llm
        requests_path = discover("requests")
        if requests_path is not None:
            self.ingest_requests(requests_path)

        # 5) events：SSE 快照（含 data/event）与 DSH --json 事件流分开处理
        sse_paths: list[Path] = []
        dsh_events: list[tuple[Path, str | None]] = []
        for value in args.events:
            candidate = Path(value)
            if self._looks_like_sse_snapshot(candidate):
                sse_paths.append(candidate)
            else:
                dsh_events.append((candidate, None))
        discovered_events = discover("events")
        if discovered_events is not None and all(
            discovered_events.resolve() != path.resolve() for path in sse_paths
        ):
            sse_paths.append(discovered_events)
        for path_item in sse_paths:
            self.ingest_events(path_item)

        # 6) http
        http_path = discover("http")
        if http_path is not None:
            self.ingest_http(http_path)

        # 7) DSH：events + session（目录约定 <run>/dsh/<task_id>/）
        dsh_sessions: list[tuple[Path, str | None]] = [
            (Path(value), None) for value in args.session
        ]
        if run_dir is not None and (run_dir / "dsh").is_dir():
            for child in sorted((run_dir / "dsh").iterdir()):
                if not child.is_dir():
                    continue
                if (child / "events.jsonl").is_file():
                    dsh_events.append((child / "events.jsonl", child.name))
                if (child / "session.v4.jsonl").is_file():
                    dsh_sessions.append((child / "session.v4.jsonl", child.name))
        for path_item, task_hint in dsh_events:
            self.ingest_dsh_events(path_item, task_hint)
        for path_item, task_hint in dsh_sessions:
            self.ingest_dsh_session(path_item, task_hint)

        # 8) L1/L2 审计与 MCP join 结果
        exec_path = discover("exec_audit")
        if exec_path is not None:
            self.ingest_exec_audit(exec_path)
        approval_path = discover("approval_audit")
        if approval_path is not None:
            self.ingest_approval_audit(approval_path)
        mcp_path = discover("mcp_links")
        if mcp_path is not None:
            self.ingest_mcp_links(mcp_path)

        # 9) D4：join 裁决（全部源摄取完之后、task span 合成之前）
        self.resolve_links()

        # 10) 合成 task span
        self.synthesize_task_spans()

        sources_absent = [name for name in EXPECTED_SOURCES if name not in self.sources]
        return {
            "run_id": self.run_id,
            "namespace": self.namespace,
            "db": str(self.store.path),
            "generated_at": datetime.now().astimezone().isoformat(timespec="microseconds"),
            "sources": self.sources,
            "unknown_kinds": sorted(self.unknown_kinds),
            "unknown_kind_counts": dict(sorted(self.unknown_kinds.items())),
            "unattributed_llm": len(self.unattributed_llm),
            "unattributed_llm_request_ids": sorted(self.unattributed_llm),
            "unattributed_http": len(self.unattributed_http),
            "unattributed_http_request_ids": sorted(self.unattributed_http),
            "unattributed_http_paths": self.unattributed_http_paths,
            "invalid_durations": len(self.invalid_duration_span_ids),
            "invalid_duration_span_ids": sorted(self.invalid_duration_span_ids),
            "review_split_from_audit": self.review_split_from_audit,
            "sources_absent": sources_absent,
            "chains": {name: (paths[0] if paths else None) for name, paths in self.chain_files.items()},
            "chain_files": {name: list(paths) for name, paths in self.chain_files.items()},
            "trace_ids": sorted(self.traces),
            "links": self.link_report,
            "dsh_task_attribution": dict(sorted(self.dsh_task_attribution.items())),
            "notes": self.notes,
            "link_rules": "obs/README.md §13",
        }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="观测摄取：多源证据 → obs_spans（8 类 span）"
    )
    parser.add_argument("--audit", default="", help="gov 审计 JSONL/NDJSON（可含 review 链）")
    parser.add_argument("--review-audit", default="", help="人审审计 JSONL（只含 review 链）")
    parser.add_argument("--trajectory", default="", help="TrajectoryRecord NDJSON")
    parser.add_argument("--requests", default="", help="requests.jsonl（引擎调用）")
    parser.add_argument(
        "--events",
        action="append",
        default=[],
        help="DSH --json 事件流（可多次；首个也接受 SSE 快照 events.ndjson）",
    )
    parser.add_argument(
        "--session", action="append", default=[], help="DSH session v4 JSONL（可多次）"
    )
    parser.add_argument("--http", default="", help="http.ndjson（ASGI 记录）")
    parser.add_argument("--journal", default="", help="网关 journal.ndjson（begin/commit）")
    parser.add_argument("--exec-audit", default="", help="L1 插件 exec-audit.ndjson（预留）")
    parser.add_argument(
        "--approval-audit", default="", help="L2 answerer approval-audit.ndjson（预留）"
    )
    parser.add_argument("--mcp-links", default="", help="MCP join 结果 mcp-links.ndjson（D2/D4）")
    parser.add_argument(
        "--require-links",
        action="store_true",
        help="join 必须全绿（分母>0、exact_ratio==1.0、heuristic<=0.05、unmapped==0），否则 exit 1",
    )
    parser.add_argument("--db", default="obs/obs.db", help="SQLite 路径（默认 obs/obs.db）")
    parser.add_argument("--run-dir", default="", help="运行目录：自动发现全部证据文件")
    parser.add_argument("--namespace", default="", help="trace_id 前缀命名空间")
    parser.add_argument("--run-id", default="", help="run 标识（默认取 --run-dir 目录名）")
    parser.add_argument("--report", default="", help="报告路径（默认 <db 目录>/ingest-report.json）")
    parser.add_argument(
        "--rebuild-spans", action="store_true", help="先清空 obs_spans（仅重建用）"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    run_dir = Path(args.run_dir) if args.run_dir else None
    if run_dir is not None and not run_dir.is_dir():
        print(f"[ingest] ERROR: --run-dir not found: {run_dir}", file=sys.stderr)
        return 2
    run_id = args.run_id or (run_dir.name if run_dir is not None else "run")
    store = ObsStore(args.db)
    try:
        if args.rebuild_spans:
            store.drop_span_kinds()
        before = store.counts()
        ingestor = Ingestor(
            store, run_id=run_id, namespace=args.namespace, run_dir=run_dir
        )
        report = ingestor.run(args)
        after = store.counts()
        report["counts_before"] = {
            "spans": before["spans"],
            "traces": before["traces"],
            "links": before["links"],
        }
        report["counts"] = {
            "spans": after["spans"],
            "traces": after["traces"],
            "kinds": after["kinds"],
            "traces_in_run": len(report["trace_ids"]),
        }
        report["spans_added"] = after["spans"] - before["spans"]
        # 本 run 的 span 按 kind 分布（供 README / check_obs 说明"每类 span 来自哪个 run"）
        kinds_in_run = {kind: 0 for kind in after["kinds"]}
        for trace_id in report["trace_ids"]:
            for span in store.spans(trace_id=trace_id):
                kinds_in_run[span["kind"]] = kinds_in_run.get(span["kind"], 0) + 1
        report["kinds_in_run"] = kinds_in_run

        report_path = Path(args.report) if args.report else (
            Path(args.db).parent / "ingest-report.json"
        )
        report_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        report_path.write_text(payload, encoding="utf-8")
        per_run = Path(args.db).parent / "ingest-reports" / f"{run_id}.json"
        per_run.parent.mkdir(parents=True, exist_ok=True)
        per_run.write_text(payload, encoding="utf-8")

        present = sorted(self_kinds(report))
        print(
            "[ingest] run_id={run_id} namespace={ns} spans=+{added} total={total} "
            "traces={traces} kinds={kinds} unknown_kinds={unknown} "
            "unattributed_llm={unattr} unattributed_http={unattr_http} "
            "invalid_durations={invalid}".format(
                run_id=report["run_id"],
                ns=report["namespace"] or "-",
                added=report["spans_added"],
                total=after["spans"],
                traces=after["traces"],
                kinds=",".join(present),
                unknown=report["unknown_kinds"],
                unattr=report["unattributed_llm"],
                unattr_http=report["unattributed_http"],
                invalid=report["invalid_durations"],
            )
        )
        absent = report["sources_absent"]
        if absent:
            print(f"[ingest] 未发现来源: {absent}")
        links = report.get("links") or {}
        print(
            "[ingest] links total={total} exact={exact} heuristic={heuristic} "
            "unmatched={unmatched} readonly={readonly} not_dsh_origin={ndo} "
            "denominator={den} exact_ratio={er} heuristic_ratio={hr} "
            "unmapped_dsh_call_id={unmapped} gaps={gaps}".format(
                total=links.get("total", 0),
                exact=(links.get("by_join_kind") or {}).get("exact", 0),
                heuristic=(links.get("by_join_kind") or {}).get("heuristic", 0),
                unmatched=links.get("unmatched", 0),
                readonly=links.get("readonly", 0),
                ndo=links.get("not_dsh_origin", 0),
                den=links.get("denominator", 0),
                er=links.get("exact_ratio"),
                hr=links.get("heuristic_ratio"),
                unmapped=links.get("unmapped_dsh_call_id", 0),
                gaps=len(links.get("gaps") or []),
            )
        )
        print(f"[ingest] report: {report_path}")
        if args.require_links:
            problems = link_problems(links)
            if problems:
                for problem in problems:
                    print(f"[ingest] LINKS FAIL: {problem}", file=sys.stderr)
                return 1
            print(
                "[ingest] LINKS OK: exact_ratio={er} heuristic_ratio={hr} "
                "unmapped_dsh_call_id={unmapped}（分母 {den}）".format(
                    er=links.get("exact_ratio"),
                    hr=links.get("heuristic_ratio"),
                    unmapped=links.get("unmapped_dsh_call_id", 0),
                    den=links.get("denominator", 0),
                )
            )
        return 0
    finally:
        store.close()


def link_problems(links: Mapping[str, Any] | None) -> list[str]:
    """`--require-links` 的硬判据：分母为 0、exact 不到 1.0、heuristic 超 0.05、有 unmapped。"""
    links = links or {}
    problems: list[str] = []
    denominator = int(links.get("denominator") or 0)
    if denominator == 0:
        problems.append("没有可 join 的写调用（分母 0）：证据不足，不能当作全绿")
    exact_ratio = links.get("exact_ratio")
    if denominator and exact_ratio != 1.0:
        problems.append(
            "write_tool_exact_join_ratio={value} != 1.0（exact={exact}/{den}，unmatched={unmatched}）".format(
                value=exact_ratio,
                exact=(links.get("by_join_kind") or {}).get("exact", 0),
                den=denominator,
                unmatched=links.get("unmatched", 0),
            )
        )
    heuristic_ratio = links.get("heuristic_ratio")
    if heuristic_ratio is not None and float(heuristic_ratio) > 0.05:
        problems.append(f"heuristic_join_ratio={heuristic_ratio} > 0.05")
    if int(links.get("unmapped_dsh_call_id") or 0) != 0:
        problems.append(
            "unmapped_dsh_call_id={n} != 0：{ids}".format(
                n=links.get("unmapped_dsh_call_id"),
                ids=(links.get("unmapped_call_ids") or [])[:5],
            )
        )
    if links.get("gaps"):
        problems.append(f"gaps={len(links['gaps'])} 条未匹配（见 report.links.gaps）")
    return problems


def self_kinds(report: Mapping[str, Any]) -> list[str]:
    kinds = report.get("counts", {}).get("kinds", {})
    return [name for name, count in kinds.items() if count]


if __name__ == "__main__":
    raise SystemExit(main())
