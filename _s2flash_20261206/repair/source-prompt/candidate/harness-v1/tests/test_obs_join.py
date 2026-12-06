#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D4：`obs_links` 的 join 规则测试（`_dsh` → exact join，跨 DSH 的树不再断在 `tc-xxxx`）。

口径以 `obs/README.md` §13 为准，本文件逐条钉住：

1. `exact` / `idempotency_key`：`(工具名映射, idempotency_key)` 命中 journal；
2. `exact` / `dsh_param`：`_dsh{session_id, call_id}` 令牌 + 工具名映射唯一确定一次调用；
   两条都成立 → `join_method="dsh_param+idempotency_key"`；
3. `heuristic` / `time_window`：只剩 ±2s 窗口，`evidence.delta_ms` 必须留痕；
4. `unmatched`：落行 + 进 `gaps`，**不丢弃**；
5. `readonly`：只读工具不写 links 行、不进任何比例分母；
6. `not_dsh_origin`：`scenario.write_artifact` 落行但不进分母。

测试用的 run-dir 是**按真实证据的字段构造的**（`journal.ndjson` / `events.jsonl` /
`meta.json` / `mcp-links.ndjson` / `exec-audit.ndjson`），不是 mock 对象；
`test_real_evidence_d3_verify_lead_*` 直接吃 `runs/e2e/d3-verify-lead` 的真证据（缺失则 skip）。
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from obs.ingest import (  # noqa: E402
    HEURISTIC_WINDOW_NS,
    NOT_DSH_TOOLS,
    READONLY_TOOLS,
    TOOL_MAP,
    WRITE_TOOLS,
    Ingestor,
    build_parser as ingest_parser,
    main as ingest_main,
    map_tool,
)
from obs.store import ObsStore  # noqa: E402
from obs.trace_view import build_view  # noqa: E402
from scripts.check_obs import _join_metrics, main as check_obs_main  # noqa: E402

#: 本地 naive 基准时刻（journal 的 `created_at` 就是本地 naive）
BASE = datetime(2026, 11, 27, 13, 18, 0, 0)


def ts(offset_ms: int = 0) -> str:
    return (BASE + timedelta(milliseconds=offset_ms)).isoformat(timespec="microseconds")


def write_ndjson(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path


def write_json(path: Path, payload: dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# 证据构造器（字段与 D3 真实产物一致）
# ---------------------------------------------------------------------------


class Run:
    """一个最小 run-dir：journal / mcp-links / exec-audit / dsh/<label>/{events,meta}。"""

    def __init__(self, root: Path, *, run_id: str = "d4-run") -> None:
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id
        self.journal: list[dict[str, Any]] = []
        self.links: list[dict[str, Any]] = []
        self.exec_rows: list[dict[str, Any]] = []
        self.sessions: dict[str, dict[str, Any]] = {}
        self.extra_audit: list[dict[str, Any]] = []
        self.approval_rows: list[dict[str, Any]] = []
        self.http_rows: list[dict[str, Any]] = []
        self.requests: list[dict[str, Any]] = []
        self._journal_seq = 0

    # -- 单次调用 -------------------------------------------------------
    def call(
        self,
        *,
        task: str = "task-0001",
        gateway_call: str = "tc-0001",
        dsh_call: str = "chatcmpl-tool-0001",
        tool: str = "biz.draft.write",
        mcp_tool: str = "mcp__business__biz_draft_write",
        idem: str = "task-0001:1",
        session_label: str = "S1-initial-01",
        session_uuid: str = "session-00000000-0000-0000-0000-000000000001",
        journal: bool = True,
        journal_idem: str | None = None,
        journal_args_digest: str = "sha256:journal-args",
        journal_task: str | None = None,
        begin_offset_ms: int = 0,
        link: bool = True,
        link_idem: str | None = None,
        link_offset_ms: int = 90,
        link_tokens: bool = True,
        link_tool: str | None = None,
        link_args_digest: str = "sha256:link-args",
        result_idem: str | None = None,
        dsh_param: bool = True,
        dsh_event: bool = True,
        write_meta: bool = True,
        token_call: str | None = None,
        session_row: bool = True,
        exec_row: bool = True,
        input_args: dict[str, Any] | None = None,
        result_payload: dict[str, Any] | None = None,
    ) -> "Run":
        journal_task = journal_task or task
        journal_idem_value = journal_idem if journal_idem is not None else idem
        link_idem_value = link_idem if link_idem is not None else idem
        result_idem_value = result_idem if result_idem is not None else idem
        token_call = token_call or f"{task}:r1"

        if journal:
            self._journal_seq += 1
            payload: dict[str, Any] = {
                "call_id": gateway_call,
                "tool": tool,
                "args": {"task_id": journal_task, "revision": 1},
                "args_digest": journal_args_digest,
                "subject": {"roles": ["clerk"], "clearance": "public", "tenant_id": "t1"},
                "autonomy": "autonomous_with_audit",
                "session_id": f"sess-{journal_task}",
                "model_id": "dsh",
                "trace_id": f"tr-{journal_task}",
            }
            if journal_idem_value:
                payload["idempotency_key"] = journal_idem_value
            self.journal.append(
                {
                    "created_at": ts(begin_offset_ms),
                    "id": self._journal_seq * 2 - 1,
                    "payload": payload,
                    "phase": "begin",
                    "step": self._journal_seq,
                    "task_id": journal_task,
                }
            )
            commit: dict[str, Any] = {
                "call_id": gateway_call,
                "result_digest": "sha256:result",
                "tool": tool,
            }
            if journal_idem_value:
                commit["idempotency_key"] = journal_idem_value
            self.journal.append(
                {
                    "created_at": ts(begin_offset_ms + 30),
                    "id": self._journal_seq * 2,
                    "payload": commit,
                    "phase": "commit",
                    "step": self._journal_seq,
                    "task_id": journal_task,
                }
            )

        if link:
            row: dict[str, Any] = {
                "ts": ts(link_offset_ms),
                "tool": link_tool or tool,
                "idempotency_key": link_idem_value,
                "args_digest": link_args_digest,
                "http_request_id": f"req-{gateway_call}",
                "http_status": 200,
                "dsh_session_id": f"dshtok-{self.run_id}-{session_label}" if link_tokens else None,
                "dsh_call_id": token_call if link_tokens else None,
                "join_kind": "exact" if link_tokens else "heuristic",
            }
            self.links.append(row)

        if not dsh_event:
            if exec_row:
                self.exec_rows.append(
                    {
                        "ts": ts(begin_offset_ms),
                        "session_id": session_uuid,
                        "tool": mcp_tool,
                        "call_id": dsh_call,
                        "verdict": "allow",
                        "rule": "allow-biz-write",
                        "args_digest": "sha256:exec-args",
                    }
                )
            return self

        session = self.sessions.setdefault(
            session_label,
            {
                "uuid": session_uuid,
                "task": task,
                "rows": [],
                "session_row": True,
                "meta": False,
            },
        )
        session["meta"] = session.get("meta", False) or write_meta
        # 一旦有调用要求"不写 session 行"，这个会话就不写（真实 events.jsonl 首行是 session）
        session["session_row"] = session.get("session_row", True) and session_row

        dsh_input = dict(input_args or {"task_id": task, "revision": 1})
        if dsh_param:
            dsh_input["_dsh"] = {
                "session_id": f"dshtok-{self.run_id}-{session_label}",
                "call_id": token_call,
            }
        session["rows"].append(
            {"type": "tool_call", "callId": dsh_call, "tool": mcp_tool, "input": dsh_input}
        )
        result = dict(result_payload or {})
        result.setdefault("tool", tool)
        result.setdefault("http_status", 200)
        if result_idem_value:
            result.setdefault("idempotency_key", result_idem_value)
            result.setdefault("join_kind", "exact")
        session["rows"].append(
            {
                "type": "tool_result",
                "callId": dsh_call,
                "status": "completed",
                "result": json.dumps(result, ensure_ascii=False),
            }
        )

        if exec_row:
            self.exec_rows.append(
                {
                    "ts": ts(begin_offset_ms),
                    "session_id": session_uuid,
                    "tool": mcp_tool,
                    "call_id": dsh_call,
                    "verdict": "allow",
                    "rule": "allow-biz-write",
                    "args_digest": "sha256:exec-args",
                }
            )
        return self

    # -- 落盘 -----------------------------------------------------------
    def write(self) -> Path:
        if self.journal:
            write_ndjson(self.root / "runtime" / "journal.ndjson", self.journal)
        if self.links:
            write_ndjson(self.root / "mcp-links.ndjson", self.links)
        if self.exec_rows:
            write_ndjson(self.root / "exec-audit.ndjson", self.exec_rows)
        if self.extra_audit:
            write_ndjson(self.root / "audit.ndjson", self.extra_audit)
        if self.approval_rows:
            write_ndjson(self.root / "approval-audit.ndjson", self.approval_rows)
        if self.http_rows:
            write_ndjson(self.root / "http.ndjson", self.http_rows)
        if self.requests:
            write_ndjson(self.root / "requests.jsonl", self.requests)
        for label, session in self.sessions.items():
            rows = []
            if session.get("session_row", True):
                rows.append({"type": "session", "sessionId": session["uuid"]})
            rows.extend(session["rows"])
            directory = self.root / "dsh" / label
            write_ndjson(directory / "events.jsonl", rows)
            if session.get("meta", True):
                write_json(
                    directory / "meta.json",
                    {
                        "task_id": label,
                        "business_task_id": session["task"],
                        "session_id": session["uuid"],
                        "scenario": "S1",
                        "stage": "initial",
                    },
                )
        return self.root


def ingest(run_dir: Path, db: Path, *, namespace: str = "", extra: list[str] | None = None) -> dict:
    report_path = db.parent / f"{db.stem}-report.json"
    argv = [
        "--run-dir",
        str(run_dir),
        "--db",
        str(db),
        "--report",
        str(report_path),
        "--run-id",
        run_dir.name,
    ]
    if namespace:
        argv += ["--namespace", namespace]
    argv += extra or []
    code = ingest_main(argv)
    assert code == 0, f"ingest 失败（exit {code}）"
    return json.loads(report_path.read_text(encoding="utf-8"))


def load_links(db: Path) -> list[dict[str, Any]]:
    store = ObsStore(db)
    try:
        return store.links()
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 1. 工具名映射表
# ---------------------------------------------------------------------------


def test_tool_map_covers_all_six_business_tools() -> None:
    assert map_tool("mcp__business__biz_read_context") == ("biz.read_context", "readonly")
    assert map_tool("mcp__business__biz_draft_validate") == ("biz.draft.validate", "readonly")
    assert map_tool("mcp__business__biz_task_status") == ("biz.task.status", "readonly")
    assert map_tool("mcp__business__biz_draft_write") == ("biz.draft.write", "write")
    assert map_tool("mcp__business__biz_draft_submit") == ("biz.draft.submit", "write")
    assert map_tool("mcp__business__biz_revision_revise") == ("biz.revision.revise", "write")
    # 网关名原样也认
    assert map_tool("biz.draft.write") == ("biz.draft.write", "write")
    # 不认识的**不猜**
    assert map_tool("mcp__business__biz_unknown") is None
    assert map_tool(None) is None
    assert READONLY_TOOLS == {
        "biz.read_context",
        "biz.draft.validate",
        "biz.task.status",
        "mcp__business__biz_read_context",
        "mcp__business__biz_draft_validate",
        "mcp__business__biz_task_status",
    }
    assert WRITE_TOOLS == {
        "biz.draft.write",
        "biz.draft.submit",
        "biz.revision.revise",
        "mcp__business__biz_draft_write",
        "mcp__business__biz_draft_submit",
        "mcp__business__biz_revision_revise",
    }
    assert READONLY_TOOLS | WRITE_TOOLS == set(TOOL_MAP)
    assert NOT_DSH_TOOLS == {"scenario.write_artifact"}
    assert HEURISTIC_WINDOW_NS == 2_000_000_000


# ---------------------------------------------------------------------------
# 2. exact / idempotency_key
# ---------------------------------------------------------------------------


def test_exact_idempotency_key_makes_one_link_row(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call(dsh_param=False)
    report = ingest(run.write(), tmp_path / "obs.db")
    links = load_links(tmp_path / "obs.db")
    assert len(links) == 1
    row = links[0]
    assert row["join_kind"] == "exact"
    assert row["join_method"] == "idempotency_key"
    assert row["gateway_call_id"] == "tc-0001"
    # dsh_call_id 必须是 DSH 的**真实** callId（不是驱动方令牌 `task-0001:r1`）
    assert row["dsh_call_id"] == "chatcmpl-tool-0001"
    assert row["dsh_session_id"] == "session-00000000-0000-0000-0000-000000000001"
    assert row["trace_id"] == "tr-task-0001"
    # args_digest 以 journal 为准
    assert row["args_digest"] == "sha256:journal-args"
    assert row["evidence"]["dsh_session_source"] == "exec_audit"
    assert report["links"]["by_join_kind"]["exact"] == 1
    assert report["links"]["by_join_kind"]["unmatched"] == 0
    assert report["links"]["denominator"] == 1
    assert report["links"]["exact_ratio"] == 1.0


def test_exact_join_records_both_args_digests_and_mismatch_flag(tmp_path: Path) -> None:
    """真实 d3 证据里 link 与 journal 的 args_digest 不一致；口径是"以 journal 为准"。"""
    run = Run(tmp_path / "run").call(
        journal_args_digest="sha256:gw", link_args_digest="sha256:biz"
    )
    ingest(run.write(), tmp_path / "obs.db")
    row = load_links(tmp_path / "obs.db")[0]
    assert row["args_digest"] == "sha256:gw"
    assert row["evidence"]["link_args_digest"] == "sha256:biz"
    assert row["evidence"]["args_digest_mismatch"] is True


# ---------------------------------------------------------------------------
# 3. exact / dsh_param
# ---------------------------------------------------------------------------


def test_exact_dsh_param_plus_idempotency_key(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call(dsh_param=True)
    ingest(run.write(), tmp_path / "obs.db")
    row = load_links(tmp_path / "obs.db")[0]
    assert row["join_kind"] == "exact"
    assert row["join_method"] == "dsh_param+idempotency_key"
    assert row["evidence"]["dsh_param"] == "verified"
    assert set(row["evidence"]["join_methods"]) == {"dsh_param", "idempotency_key"}


def test_dsh_param_tokens_alone_cannot_reach_journal(tmp_path: Path) -> None:
    """只有 `_dsh`、没有 link 行、result 里也没有幂等键 → **如实记 unmatched**。

    原因：`_dsh{session_id, call_id}` 是驱动方发下去的**一步**令牌，网关 `journal.payload`
    里根本没有它（只有 `call_id=tc-xxxx` / `session_id=sess-xxx`），所以令牌能证明"这是哪一次
    DSH 调用"，但不能证明"对应哪一行 journal"。实现选择不猜，落 `unmatched` 并进 gaps。
    """
    run = Run(tmp_path / "run").call(link=False, result_idem="", journal=True)
    report = ingest(run.write(), tmp_path / "obs.db")
    links = {row["gateway_call_id"]: row for row in load_links(tmp_path / "obs.db")}
    # 两侧各留一行：DSH 侧 unmatched 行 + 网关侧孤儿行（`no_dsh_event`），
    # 因为无法证明它们是同一次调用 —— 不合并、也不丢弃。
    assert len(links) == 2
    dsh_row = links["unmatched:dsh:chatcmpl-tool-0001"]
    assert dsh_row["join_kind"] == "unmatched"
    assert dsh_row["evidence"]["reason"] == "no_journal_row"
    assert dsh_row["evidence"]["source"] == "dsh_events"
    # 真实 callId 仍然留下（只是没有 gw 侧）
    assert dsh_row["dsh_call_id"] == "chatcmpl-tool-0001"
    journal_row = links["tc-0001"]
    assert journal_row["join_kind"] == "unmatched"
    assert journal_row["evidence"]["reason"] == "no_dsh_event"
    # 分母只数 DSH 侧写调用 → 1（网关侧孤儿不占分母）
    assert report["links"]["denominator"] == 1
    assert report["links"]["dsh_unmatched"] == 1
    assert report["links"]["journal_only_unmatched"] == 1
    assert sorted(gap["reason"] for gap in report["links"]["gaps"]) == [
        "no_dsh_event",
        "no_journal_row",
    ]
    assert report["links"]["unmapped_dsh_call_id"] == 1


# ---------------------------------------------------------------------------
# 4. heuristic / time_window 与 ±2s 边界
# ---------------------------------------------------------------------------


def test_heuristic_time_window_marks_delta(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call(
        journal_idem="task-0001:1", link_idem="task-0001:1-scrambled",
        result_idem="task-0001:1-scrambled", begin_offset_ms=0, link_offset_ms=500,
    )
    report = ingest(run.write(), tmp_path / "obs.db")
    row = load_links(tmp_path / "obs.db")[0]
    assert row["join_kind"] == "heuristic"
    assert row["join_method"] == "time_window"
    assert row["gateway_call_id"] == "tc-0001"
    assert row["evidence"]["delta_ms"] == 500.0
    assert row["evidence"]["window_ms"] == 2000.0
    assert row["evidence"]["link_ts_ns"] > 0
    # `_dsh` 令牌仍然证明了这是哪一次 DSH 调用（只是 journal 侧只能靠时间窗）
    assert row["dsh_call_id"] == "chatcmpl-tool-0001"
    assert row["evidence"]["dsh_param"] == "verified"
    assert report["links"]["denominator"] == 1
    assert report["links"]["heuristic_ratio"] == 1.0
    assert report["links"]["exact_ratio"] == 0.0


def test_heuristic_boundary_1999ms_still_matches(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call(
        journal_idem="task-0001:1", link_idem="scrambled", result_idem="scrambled",
        link_offset_ms=1999,
    )
    ingest(run.write(), tmp_path / "obs.db")
    row = load_links(tmp_path / "obs.db")[0]
    assert row["join_kind"] == "heuristic"
    assert row["evidence"]["delta_ms"] == 1999.0


def test_heuristic_boundary_2001ms_is_unmatched(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call(
        journal_idem="task-0001:1", link_idem="scrambled", result_idem="scrambled",
        link_offset_ms=2001,
    )
    report = ingest(run.write(), tmp_path / "obs.db")
    row = load_links(tmp_path / "obs.db")[0]
    assert row["join_kind"] == "unmatched"
    assert row["evidence"]["reason"] == "no_journal_row"
    # 窗口没命中也要留痕（window_ms 在 evidence 里）
    assert row["evidence"]["window_ms"] == 2000.0
    assert report["links"]["by_join_kind"]["heuristic"] == 0
    assert report["links"]["denominator"] == 1
    # 两侧各留一行：DSH 侧 unmatched + 网关侧孤儿（no_dsh_event）；只有前者占分母
    assert report["links"]["dsh_unmatched"] == 1
    assert report["links"]["journal_only_unmatched"] == 1
    assert report["links"]["unmatched"] == 2


def test_heuristic_refuses_to_pick_when_two_candidates_tie(tmp_path: Path) -> None:
    """两个 journal 行都在窗口内且 |Δt| 相同 → `ambiguous`，不猜。"""
    run = Run(tmp_path / "run")
    run.call(
        task="task-0001", gateway_call="tc-0001", dsh_call="chatcmpl-tool-0001",
        journal_idem="key-a", link=False, begin_offset_ms=-1000,
    )
    run.call(
        task="task-0001", gateway_call="tc-0001", dsh_call="chatcmpl-tool-0002",
        journal=False, link=True, link_idem="scrambled", link_offset_ms=0, dsh_param=False,
    )
    run.call(
        task="task-0001", gateway_call="tc-0002", dsh_call="chatcmpl-tool-0003",
        journal=True, journal_idem="key-b", link=False, begin_offset_ms=1000,
    )
    report = ingest(run.write(), tmp_path / "obs.db")
    rows = {row["gateway_call_id"]: row for row in load_links(tmp_path / "obs.db")}
    heuristic = [row for row in rows.values() if row["join_kind"] == "heuristic"]
    assert heuristic == []
    assert any(row["evidence"].get("reason") == "ambiguous" for row in rows.values())
    assert report["links"]["unmatched"] >= 1


# ---------------------------------------------------------------------------
# 5. unmatched 不丢弃
# ---------------------------------------------------------------------------


def test_unmatched_keeps_row_and_reports_gap(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call(journal=False, idem="task-0009:1")
    report = ingest(run.write(), tmp_path / "obs.db")
    links = load_links(tmp_path / "obs.db")
    assert len(links) == 1
    row = links[0]
    assert row["join_kind"] == "unmatched"
    assert row["evidence"]["reason"] == "no_journal_row"
    assert row["dsh_call_id"] == "chatcmpl-tool-0001"
    gaps = report["links"]["gaps"]
    assert len(gaps) == 1
    assert gaps[0]["reason"] == "no_journal_row"
    assert gaps[0]["dsh_call_id"] == "chatcmpl-tool-0001"
    assert report["links"]["denominator"] == 1
    assert report["links"]["exact_ratio"] == 0.0


def test_journal_write_without_dsh_event_is_a_gap(tmp_path: Path) -> None:
    """网关有写、DSH 侧完全没有这次调用 → `no_dsh_event`（不是 not_dsh_origin）。"""
    run = Run(tmp_path / "run")
    run.call(task="task-0001", gateway_call="tc-0001", dsh_call="chatcmpl-tool-0001")
    run.call(
        task="task-0001", gateway_call="tc-0002", dsh_call="chatcmpl-tool-0002",
        link=False, journal=True, journal_idem="task-0001:2", journal_task="task-0001",
        begin_offset_ms=10_000, dsh_event=False, exec_row=False,
    )
    report = ingest(run.write(), tmp_path / "obs.db")
    reasons = sorted(gap["reason"] for gap in report["links"]["gaps"])
    assert reasons == ["no_dsh_event"]
    rows = {row["gateway_call_id"]: row for row in load_links(tmp_path / "obs.db")}
    assert rows["tc-0002"]["join_kind"] == "unmatched"
    assert rows["tc-0002"]["evidence"]["reason"] == "no_dsh_event"
    assert rows["tc-0001"]["join_kind"] == "exact"
    # 网关侧孤儿不占分母
    assert report["links"]["journal_only_unmatched"] == 1
    assert report["links"]["denominator"] == 1


def test_ambiguous_duplicate_idempotency_key_is_not_guessed(tmp_path: Path) -> None:
    run = Run(tmp_path / "run")
    run.call(task="task-0001", gateway_call="tc-0001", dsh_call="chatcmpl-tool-0001",
             idem="dup-key", link=False)
    run.call(task="task-0002", gateway_call="tc-0002", dsh_call="chatcmpl-tool-0002",
             idem="dup-key", link=False, session_label="S1-initial-02",
             session_uuid="session-00000000-0000-0000-0000-000000000002")
    run.call(task="task-0001", gateway_call="tc-0009", dsh_call="chatcmpl-tool-0009",
             journal=False, link=True, idem="dup-key", dsh_param=False, begin_offset_ms=50_000,
             link_offset_ms=50_000)
    report = ingest(run.write(), tmp_path / "obs.db")
    ambiguous = [
        gap for gap in report["links"]["gaps"] if gap["reason"] == "ambiguous"
    ]
    assert len(ambiguous) == 1
    assert ambiguous[0]["tool"] == "biz.draft.write"


# ---------------------------------------------------------------------------
# 6. readonly 不进分母
# ---------------------------------------------------------------------------


def test_readonly_calls_are_counted_but_never_in_denominator(tmp_path: Path) -> None:
    run = Run(tmp_path / "run")
    run.call(task="task-0001", gateway_call="tc-0001", dsh_call="chatcmpl-tool-0001")
    readonly = [
        ("mcp__business__biz_read_context", "biz.read_context", "chatcmpl-tool-read"),
        ("mcp__business__biz_draft_validate", "biz.draft.validate", "chatcmpl-tool-valid"),
        ("mcp__business__biz_task_status", "biz.task.status", "chatcmpl-tool-status"),
    ]
    for index, (mcp_tool, tool, call_id) in enumerate(readonly):
        run.call(
            task="task-0001", gateway_call=f"tc-10{index}", dsh_call=call_id,
            tool=tool, mcp_tool=mcp_tool, idem="", journal=False, link=False,
            dsh_param=False, result_idem="", begin_offset_ms=1000 + index,
        )
    report = ingest(run.write(), tmp_path / "obs.db")
    links = load_links(tmp_path / "obs.db")
    # 只读工具**不写** links 行
    assert [row["join_kind"] for row in links] == ["exact"]
    assert report["links"]["readonly"] == 3
    assert len(report["links"]["readonly_call_ids"]) == 3
    assert report["links"]["denominator"] == 1
    assert report["links"]["exact_ratio"] == 1.0
    store = ObsStore(tmp_path / "obs.db")
    try:
        spans = store.spans(kind="tool")
    finally:
        store.close()
    assert len([span for span in spans if span["attrs"].get("dsh_side")]) == 4


# ---------------------------------------------------------------------------
# 7. not_dsh_origin 不进分母
# ---------------------------------------------------------------------------


def test_scenario_write_artifact_is_not_dsh_origin(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call()
    run.call(
        task="task-0001", gateway_call="tc-0500", dsh_call="chatcmpl-tool-none",
        tool="scenario.write_artifact", mcp_tool="scenario.write_artifact",
        idem="task-0001:2:final.md", journal=True, link=False, exec_row=False,
        begin_offset_ms=5000,
    )
    report = ingest(run.write(), tmp_path / "obs.db")
    rows = {row["gateway_call_id"]: row for row in load_links(tmp_path / "obs.db")}
    assert rows["tc-0500"]["join_kind"] == "not_dsh_origin"
    assert rows["tc-0500"]["join_method"] is None
    assert rows["tc-0500"]["evidence"]["reason"] == "no_dsh_counterpart"
    assert report["links"]["not_dsh_origin"] == 1
    assert report["links"]["denominator"] == 1
    assert report["links"]["exact_ratio"] == 1.0


# ---------------------------------------------------------------------------
# 8. 幂等 / 合并 evidence
# ---------------------------------------------------------------------------


def test_reingest_same_run_keeps_link_rows_stable(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call()
    db = tmp_path / "obs.db"
    ingest(run.write(), db)
    first = load_links(db)
    ingest(run.write(), db)
    second = load_links(db)
    assert len(first) == len(second) == 1
    assert first[0]["join_kind"] == second[0]["join_kind"]
    assert first[0]["gateway_call_id"] == second[0]["gateway_call_id"]
    counts = ObsStore(db).counts()
    assert counts["links"] == 1


def test_upsert_link_twice_merges_evidence(tmp_path: Path) -> None:
    store = ObsStore(tmp_path / "obs.db")
    try:
        store.upsert_link(
            trace_id="tr-task-0001",
            gateway_call_id="tc-0001",
            dsh_session_id="session-a",
            dsh_call_id="chatcmpl-tool-1",
            args_digest="sha256:a",
            join_kind="exact",
            join_method="idempotency_key",
            evidence={"source": "mcp_links", "delta_ms": 1.0},
        )
        store.upsert_link(
            trace_id="tr-task-0001",
            gateway_call_id="tc-0001",
            evidence={"note": "second pass", "delta_ms": 2.0},
        )
        rows = store.links()
        assert len(rows) == 1
        assert rows[0]["evidence"]["source"] == "mcp_links"
        assert rows[0]["evidence"]["note"] == "second pass"
        assert rows[0]["evidence"]["delta_ms"] == 2.0
        assert rows[0]["dsh_call_id"] == "chatcmpl-tool-1"
        assert rows[0]["args_digest"] == "sha256:a"
    finally:
        store.close()


# ---------------------------------------------------------------------------
# 9. unmapped_dsh_call_id
# ---------------------------------------------------------------------------


def test_unmapped_dsh_call_id_counts_unjoined_write_calls(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call()
    run.call(
        task="task-0002", gateway_call="tc-0002", dsh_call="chatcmpl-tool-lost",
        idem="task-0002:1", journal=False, link=False, link_offset_ms=0,
        begin_offset_ms=100_000, session_label="S1-initial-02",
        session_uuid="session-00000000-0000-0000-0000-000000000002",
    )
    report = ingest(run.write(), tmp_path / "obs.db")
    assert report["links"]["write_calls"] == 2
    assert report["links"]["unmapped_call_ids"] == ["chatcmpl-tool-lost"]
    assert report["links"]["unmapped_dsh_call_id"] == 1
    all_good = Run(tmp_path / "run2").call()
    clean = ingest(all_good.write(), tmp_path / "obs2.db")
    assert clean["links"]["unmapped_dsh_call_id"] == 0


# ---------------------------------------------------------------------------
# 10. 未知工具名（不猜）
# ---------------------------------------------------------------------------


def test_unknown_tool_name_is_tool_map_missing(tmp_path: Path) -> None:
    run = Run(tmp_path / "run").call(
        tool="biz.widget.frobnicate",
        mcp_tool="mcp__business__biz_unknown",
        link_tool="biz.widget.frobnicate",
    )
    report = ingest(run.write(), tmp_path / "obs.db")
    row = load_links(tmp_path / "obs.db")[0]
    assert row["join_kind"] == "unmatched"
    assert row["evidence"]["reason"] == "tool_map_missing"
    assert row["gateway_call_id"].startswith("unmatched:")
    assert report["links"]["gaps"][0]["reason"] == "tool_map_missing"


def test_unknown_gateway_tool_in_journal_is_never_guessed(tmp_path: Path) -> None:
    """journal 里出现映射表之外的工具名 → 落 not_dsh_origin（不猜成任何 DSH 调用）。"""
    run = Run(tmp_path / "run").call()
    run.call(
        task="task-0001", gateway_call="tc-0700", dsh_call="chatcmpl-tool-x",
        tool="lab.write_record", mcp_tool="lab.write_record", journal=True, link=False,
        exec_row=False, idem="lab-1", begin_offset_ms=9000,
    )
    ingest(run.write(), tmp_path / "obs.db")
    rows = {row["gateway_call_id"]: row for row in load_links(tmp_path / "obs.db")}
    assert rows["tc-0700"]["join_kind"] == "not_dsh_origin"
    assert rows["tc-0001"]["join_kind"] == "exact"


# ---------------------------------------------------------------------------
# 11. dsh_session_id 的来源优先级
# ---------------------------------------------------------------------------


def test_dsh_session_id_prefers_exec_audit_then_events_then_driver_token(
    tmp_path: Path,
) -> None:
    run = Run(tmp_path / "run")
    run.call(task="task-0001", gateway_call="tc-1001", dsh_call="chatcmpl-tool-1001",
             idem="task-0001:1", exec_row=True, token_call="task-0001:r1")
    run.call(task="task-0001", gateway_call="tc-1002", dsh_call="chatcmpl-tool-1002",
             idem="task-0001:2", journal_idem="task-0001:2", link_idem="task-0001:2",
             exec_row=False, begin_offset_ms=2000, link_offset_ms=2090,
             token_call="task-0001:r2")
    # 第三个：没有 exec-audit 行、没有 events 的 session 行、也没有 meta.json
    # → 只能退回驱动方令牌，并显式标 `dsh_session_source="driver_token"`
    run.call(task="task-0001", gateway_call="tc-1003", dsh_call="chatcmpl-tool-1003",
             idem="task-0001:3", exec_row=False, session_label="S9-nometa",
             write_meta=False, session_row=False, begin_offset_ms=4000, link_offset_ms=4090,
             token_call="task-0001:r3")
    ingest(run.write(), tmp_path / "obs.db")
    rows = {row["gateway_call_id"]: row for row in load_links(tmp_path / "obs.db")}
    assert rows["tc-1001"]["dsh_session_id"] == "session-00000000-0000-0000-0000-000000000001"
    assert rows["tc-1001"]["evidence"]["dsh_session_source"] == "exec_audit"
    assert rows["tc-1002"]["evidence"]["dsh_session_source"] == "dsh_events"
    assert rows["tc-1003"]["dsh_session_id"] == "dshtok-d4-run-S9-nometa"
    assert rows["tc-1003"]["evidence"]["dsh_session_source"] == "driver_token"


# ---------------------------------------------------------------------------
# 12. check_obs 的三项 join 指标（口径 + --require-links 硬断言）
# ---------------------------------------------------------------------------


def _kind_complete_run(root: Path, *, mode: str = "exact") -> Path:
    """8 类 span 各 ≥1 的最小 run-dir（供 check_obs 全绿/全红用）。

    `mode="exact"`：写调用能 join（全绿）；
    `mode="unmatched"`：写调用对不上 journal（join 指标 FAIL）；
    `mode="no_dsh"`：写调用只有网关侧（DSH 侧完全没有这次调用，用于"零 links"场景）。
    """
    run = Run(root, run_id="d4-mini")
    if mode == "exact":
        run.call(journal=True, idem="task-9001:1")
    elif mode == "unmatched":
        run.call(journal=False, idem="task-9001:1", link_idem="task-9001:1")
    elif mode == "no_dsh":
        run.call(journal=True, idem="task-9001:1", link=False, dsh_event=False, exec_row=False)
    else:  # pragma: no cover - 防止拼错 mode
        raise ValueError(mode)
    run.extra_audit = [
        {
            "chain": "control",
            "kind": "decision.made",
            "task_id": "task-9001",
            "seq": 1,
            "ts": ts(0),
            "tool": "biz.draft.write",
            "fields": {"tool_call_id": "tc-0001", "verdict": "allow"},
        },
        {
            "chain": "control",
            "kind": "tool.executed",
            "task_id": "task-9001",
            "seq": 2,
            "ts": ts(10),
            "tool": "biz.draft.write",
            "fields": {"tool_call_id": "tc-0001", "latency_ms": 10},
        },
        {
            "chain": "review",
            "kind": "review.submitted",
            "task_id": "task-9001",
            "seq": 3,
            "ts": ts(20),
            "fields": {"request_id": "rv-1", "revision": 2},
        },
        {
            "chain": "review",
            "kind": "revision.created",
            "task_id": "task-9001",
            "seq": 4,
            "ts": ts(30),
            "fields": {"request_id": "rv-1", "revision": 2},
        },
    ]
    run.approval_rows = [
        {"ts": ts(40), "approval_id": "ap-1", "resolution": "approved", "task_id": "task-9001"}
    ]
    run.http_rows = [
        {
            "method": "POST",
            "path": "/v1/scenarios/tasks/task-9001/drafts",
            "status": 200,
            "task_hint": "task-9001",
            "started_ns": 1,
            "ended_ns": 2,
        }
    ]
    run.requests = [
        {"request_id": "rv-1", "ts": ts(30), "latency_ms": 5, "ok": True, "model": "fake"}
    ]
    return run.write()


def _check_obs(db: Path, *extra: str) -> int:
    return check_obs_main(
        [
            "--db",
            str(db),
            "--assert",
            "--min-spans",
            "1",
            "--min-traces",
            "1",
            *extra,
        ]
    )


def test_check_obs_require_links_green_exits_zero(tmp_path: Path, capsys) -> None:
    run_dir = _kind_complete_run(tmp_path / "run")
    report = ingest(run_dir, tmp_path / "obs.db")
    assert report["links"]["exact_ratio"] == 1.0
    code = _check_obs(tmp_path / "obs.db", "--require-links")
    out = capsys.readouterr().out
    assert code == 0, out
    assert "PASS  write_tool_exact_join_ratio" in out
    assert "PASS  join_exact_ratio" in out
    assert "PASS  join_heuristic_ratio" in out
    assert "PASS  join_unmapped" in out
    assert "1/1 写调用" in out


def test_check_obs_require_links_red_exits_one(tmp_path: Path, capsys) -> None:
    run_dir = _kind_complete_run(tmp_path / "run", mode="unmatched")
    ingest(run_dir, tmp_path / "obs.db")
    code = _check_obs(tmp_path / "obs.db", "--require-links")
    out = capsys.readouterr().out
    assert code == 1, out
    assert "FAIL  write_tool_exact_join_ratio" in out
    assert "FAIL  join_unmapped" in out


def test_check_obs_skips_join_metrics_without_require_links(tmp_path: Path, capsys) -> None:
    """没有 links 行时：不加 `--require-links` → SKIP；加了 → FAIL。"""
    from sqlalchemy import delete

    from obs.store import LinkRow

    run_dir = _kind_complete_run(tmp_path / "run", mode="no_dsh")
    ingest(run_dir, tmp_path / "obs.db")
    store = ObsStore(tmp_path / "obs.db")
    try:
        with store.session() as session:
            session.execute(delete(LinkRow))
            session.commit()
    finally:
        store.close()
    assert _check_obs(tmp_path / "obs.db") == 0
    assert "SKIP  write_tool_exact_join_ratio" in capsys.readouterr().out
    assert _check_obs(tmp_path / "obs.db", "--require-links") == 1


def test_check_obs_metrics_follow_readonly_and_not_dsh_origin(tmp_path: Path) -> None:
    store = ObsStore(tmp_path / "obs.db")
    try:
        for index, (kind, method) in enumerate(
            [
                ("exact", "idempotency_key"),
                ("heuristic", "time_window"),
                ("unmatched", None),
                ("readonly", None),
                ("not_dsh_origin", None),
            ]
        ):
            store.upsert_link(
                trace_id="tr-task-0001",
                gateway_call_id=f"tc-000{index}",
                dsh_call_id=None if kind in ("not_dsh_origin",) else f"chatcmpl-tool-{index}",
                join_kind=kind,
                join_method=method,
                evidence={"tool": "biz.draft.write"},
            )
        metrics = _join_metrics(store.links(), store.spans())
    finally:
        store.close()
    assert metrics["denominator"] == 3  # exact + heuristic + unmatched
    assert metrics["exact_ratio"] == round(1 / 3, 4)
    assert metrics["heuristic_ratio"] == round(1 / 3, 4)
    assert metrics["readonly"] == 1
    assert metrics["not_dsh_origin"] == 1
    assert [gap["join_kind"] for gap in metrics["gaps"]] == ["unmatched"]


def test_ingest_require_links_exits_one_when_join_incomplete(tmp_path: Path) -> None:
    """`ingest --require-links`：join 不全绿 → exit 1（不静默当成成功）。"""
    run = Run(tmp_path / "run").call(journal=False, idem="task-0009:1")
    report_path = tmp_path / "report.json"
    code = ingest_main(
        [
            "--run-dir",
            str(run.write()),
            "--db",
            str(tmp_path / "obs.db"),
            "--report",
            str(report_path),
            "--run-id",
            "d4-red",
            "--require-links",
        ]
    )
    assert code == 1
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["links"]["exact_ratio"] == 0.0
    assert report["links"]["unmapped_dsh_call_id"] == 1
    # 报告仍然落盘（失败不等于不写证据）
    assert report["links"]["gaps"][0]["reason"] == "no_journal_row"


def test_ingest_require_links_fails_when_there_is_nothing_to_join(tmp_path: Path) -> None:
    """分母 0（整轮只有只读调用）也不能算全绿：证据不足就 exit 1。"""
    run = Run(tmp_path / "run").call(
        tool="biz.read_context",
        mcp_tool="mcp__business__biz_read_context",
        idem="",
        journal=False,
        link=False,
        dsh_param=False,
        result_idem="",
    )
    code = ingest_main(
        [
            "--run-dir",
            str(run.write()),
            "--db",
            str(tmp_path / "obs.db"),
            "--report",
            str(tmp_path / "report.json"),
            "--run-id",
            "d4-empty",
            "--require-links",
        ]
    )
    assert code == 1
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["links"]["denominator"] == 0
    assert report["links"]["readonly"] == 1
    assert report["links"]["exact_ratio"] is None


# ---------------------------------------------------------------------------
# 13. trace_view：join 注解（最小追加，不破坏 build_view 的两参调用）
# ---------------------------------------------------------------------------


def test_trace_view_annotates_both_sides_and_keeps_two_arg_call(tmp_path: Path) -> None:
    store = ObsStore(tmp_path / "obs.db")
    try:
        dsh_span = store.upsert_span(
            span_id="span-dsh",
            trace_id="tr-task-0001",
            kind="tool",
            name="mcp__business__biz_draft_write",
            start_ns=1,
            end_ns=2,
            attrs={"call_id": "chatcmpl-tool-1", "dsh_side": True},
        )
        gov_span = store.upsert_span(
            span_id="span-gov",
            trace_id="tr-task-0001",
            kind="tool",
            name="biz.draft.write",
            start_ns=1,
            end_ns=2,
            attrs={"tool_call_id": "tc-0001"},
        )
        readonly_span = store.upsert_span(
            span_id="span-read",
            trace_id="tr-task-0001",
            kind="tool",
            name="mcp__business__biz_read_context",
            start_ns=1,
            end_ns=2,
            attrs={"call_id": "chatcmpl-tool-9", "dsh_side": True},
        )
        store.upsert_link(
            trace_id="tr-task-0001",
            gateway_call_id="tc-0001",
            dsh_call_id="chatcmpl-tool-1",
            dsh_session_id="session-a",
            join_kind="exact",
            join_method="idempotency_key",
        )
        spans = store.spans(trace_id="tr-task-0001")
        links = store.links(trace_id="tr-task-0001")
    finally:
        store.close()

    plain = build_view(spans, "tr-task-0001")  # obs/api.py 的两参调用
    assert "joins" not in plain["meta"]

    def collect(view: dict[str, Any]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}

        def walk(node: dict[str, Any]) -> None:
            out[node["span_id"]] = node
            for child in node["children"]:
                walk(child)

        for root in view["roots"]:
            walk(root)
        return out

    plain_nodes = collect(plain)
    assert "join" not in plain_nodes[dsh_span]
    assert "join_text" not in plain_nodes[gov_span]

    view = build_view(spans, "tr-task-0001", links)
    nodes = collect(view)
    assert nodes[dsh_span]["join_text"] == (
        "join=exact(idempotency_key) dsh=chatcmpl-tool-1 gw=tc-0001"
    )
    assert nodes[gov_span]["join_text"] == nodes[dsh_span]["join_text"]
    assert nodes[dsh_span]["join"]["gateway_call_id"] == "tc-0001"
    assert nodes[readonly_span]["join_text"] == "join=readonly"
    assert view["meta"]["joins"]["annotated"] == 2
    assert view["meta"]["joins"]["readonly"] == 1


def test_trace_view_marks_unmatched_tool_node(tmp_path: Path) -> None:
    store = ObsStore(tmp_path / "obs.db")
    try:
        span_id = store.upsert_span(
            span_id="span-x",
            trace_id="tr-task-0001",
            kind="tool",
            name="biz.draft.submit",
            start_ns=1,
            end_ns=2,
            attrs={"tool_call_id": "tc-9999"},
        )
        spans = store.spans(trace_id="tr-task-0001")
        links = [
            {
                "trace_id": "tr-task-0001",
                "gateway_call_id": "tc-0001",
                "dsh_call_id": None,
                "join_kind": "exact",
                "join_method": "idempotency_key",
            }
        ]
    finally:
        store.close()
    view = build_view(spans, "tr-task-0001", links)
    node = view["roots"][0]
    assert node["span_id"] == span_id
    assert node["join_text"] == "join=unmatched"


# ---------------------------------------------------------------------------
# 14. 真证据回归（D3 的 d3-verify-lead；缺证据则 skip）
# ---------------------------------------------------------------------------

REAL_RUN = ROOT / "runs" / "e2e" / "d3-verify-lead"


@pytest.mark.skipif(not REAL_RUN.is_dir(), reason="缺少 runs/e2e/d3-verify-lead 真证据")
def test_real_evidence_d3_verify_lead_joins_all_14_write_calls(tmp_path: Path) -> None:
    report = ingest(REAL_RUN, tmp_path / "obs.db", extra=["--require-links"])
    links = report["links"]
    assert links["by_join_kind"]["exact"] == 14
    assert links["denominator"] == 14
    assert links["exact_ratio"] == 1.0
    assert links["unmapped_dsh_call_id"] == 0
    assert links["gaps"] == []
    assert links["readonly"] == 15
    assert links["not_dsh_origin"] == 6
    rows = load_links(tmp_path / "obs.db")
    exact = [row for row in rows if row["join_kind"] == "exact"]
    assert all(row["join_method"] == "dsh_param+idempotency_key" for row in exact)
    assert all(row["dsh_call_id"].startswith("chatcmpl-tool-") for row in exact)
    assert all(row["dsh_session_id"].startswith("session-") for row in exact)
    # 期望的 tc 集合直接从真 journal 里取（14 个 biz.* begin 行），不靠硬编码序号
    journal = [
        json.loads(line)
        for line in (REAL_RUN / "runtime" / "journal.ndjson")
        .read_text(encoding="utf-8-sig")
        .splitlines()
        if line.strip()
    ]
    expected_tc = {
        row["payload"]["call_id"]
        for row in journal
        if row.get("phase") == "begin" and row["payload"]["tool"] in WRITE_TOOLS
    }
    assert len(expected_tc) == 14
    assert {row["gateway_call_id"] for row in exact} == expected_tc
    # 跨 DSH 的树：DSH 侧调用被挂到业务 trace（tr-task-0001），不再各自成树
    traces = ObsStore(tmp_path / "obs.db").trace_ids()
    assert "tr-task-0001" in traces
    assert "tr-S2-initial-01" not in traces


@pytest.mark.skipif(not REAL_RUN.is_dir(), reason="缺少 runs/e2e/d3-verify-lead 真证据")
def test_real_evidence_finalize_denied_lands_in_tree(tmp_path: Path) -> None:
    """D2 的 `finalize.denied` 必须进观测树（revision 层、status=denied），不再落 unknown_kinds。"""
    report = ingest(REAL_RUN, tmp_path / "obs.db")
    assert report["unknown_kinds"] == []
    store = ObsStore(tmp_path / "obs.db")
    try:
        spans = store.spans(trace_id="tr-task-0001", kind="revision")
    finally:
        store.close()
    denied = [span for span in spans if span["name"] == "finalize.denied"]
    assert len(denied) == 1
    span = denied[0]
    assert span["status"] == "denied"
    assert span["attrs"]["state"] == "pending_review"
    assert span["attrs"]["actor_id"] == "clerk-01"
    assert span["attrs"]["revision"] == 1
    assert span["attrs"]["audit_kind"] == "finalize.denied"
    assert span["duration_ms"] == 0.0
