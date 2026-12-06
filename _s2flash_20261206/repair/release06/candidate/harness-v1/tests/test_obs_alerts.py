"""D5 验收：三条红线告警（`obs/alerts.py`）+ 观测 API（`obs/api.py`）。

全部用 `tmp_path` 建**真** `ObsStore` 与真审计链文件，不写仓库里的 `obs/obs.db`、
不碰 `runs/`（只读既有 DB 的用例只有 §验收里的命令行）。

三条红线的口径见 `obs/README.md` §12；这里只断言行为：
命中一次 / 不命中一次 / `dedup_hit=true` 不算 / SKIP 与 PASS 可区分 /
破坏链能报出 `first_broken_seq` / API 树节点数与 `store.counts()` 一致。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from gov_harness.models import audit_hash
from obs.alerts import ALERT_ORDER, evaluate
from obs.api import make_router
from obs.store import ObsStore, make_span_id

BASE_NS = 1_700_000_000_000_000_000
SEC = 1_000_000_000


# ---------------------------------------------------------------------------
# 造数据的小工具
# ---------------------------------------------------------------------------


def open_store(tmp_path: Path) -> ObsStore:
    return ObsStore(tmp_path / "obs.db")


def add_span(
    store: ObsStore,
    *,
    kind: str = "tool",
    trace_id: str = "tr-task-0001",
    task_id: str = "task-0001",
    key: str = "k1",
    name: str = "scenario.write_artifact",
    status: str = "ok",
    start_ns: int | None = BASE_NS,
    end_ns: int | None = BASE_NS + SEC,
    attrs: dict | None = None,
    parent_span_id: str | None = None,
) -> str:
    """`key` 决定 span_id（同 key 会 upsert 合并），`attrs` 决定幂等键等属性。"""
    span_id = make_span_id(trace_id, kind, "test", key)
    store.upsert_span(
        span_id=span_id,
        trace_id=trace_id,
        kind=kind,
        name=name,
        start_ns=start_ns,
        end_ns=end_ns,
        status=status,
        task_id=task_id,
        attrs=dict(attrs or {}),
        parent_span_id=parent_span_id,
        source_ref={"source": "test", "key": key},
    )
    return span_id


def add_tool_span(store: ObsStore, *, span_key: str, idem: str, dedup_hit=None, **kwargs) -> str:
    attrs = {"idempotency_key": idem}
    if dedup_hit is not None:
        attrs["dedup_hit"] = dedup_hit
    return add_span(store, kind="tool", key=span_key, attrs=attrs, **kwargs)


def write_chain(path: Path, *, broken_at: int | None = None, rows: int = 3) -> Path:
    """手写一条合法的 hash 链；`broken_at=N` 把第 N 行的 hash 改坏（但保留 seq）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    prev = ""
    lines: list[str] = []
    for seq in range(1, rows + 1):
        body = {
            "seq": seq,
            "ts": f"2026-11-27T09:0{seq}:00",
            "kind": "decision.made",
            "task_id": "task-0001",
            "tool": "scenario.write_artifact",
            "fields": {"verdict": "allow", "row": seq},
            "prev_hash": prev,
        }
        digest = audit_hash(prev, body)
        if broken_at == seq:
            digest = "sha256:" + "0" * 64
        lines.append(json.dumps({**body, "hash": digest}, ensure_ascii=False, sort_keys=True))
        prev = digest
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_report(path: Path, *, control: Path, review: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                "chains": {"control": str(control), "review": str(review)},
                "chain_files": {"control": [str(control)], "review": [str(review)]},
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return path


def make_dsh_run(
    run_dir: Path,
    *,
    name: str = "task-0001",
    exit_code: int = 0,
    timed_out: bool = False,
    final: bool = True,
    write_events: bool = True,
    meta: dict | None = None,
) -> Path:
    """D3 形态：`run_dir/dsh/<task_id>/{meta.json,events.jsonl}`。"""
    run = run_dir / "dsh" / name
    run.mkdir(parents=True, exist_ok=True)
    payload = {
        "exit_code": exit_code,
        "timed_out": timed_out,
        "event_lines": 3,
        "tool_calls": 1,
        "session_id": "sess-d5",
    }
    payload.update(meta or {})
    (run / "meta.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    if write_events:
        rows = [
            {"type": "session", "sessionId": "sess-d5"},
            {"type": "tool_call", "callId": "c1", "tool": "read"},
        ]
        rows.append({"type": "final", "text": "done"} if final else {"type": "text", "text": "…"})
        (run / "events.jsonl").write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
            encoding="utf-8",
        )
    return run


def alerts_by_name(result: dict) -> dict[str, dict]:
    return {alert["name"]: alert for alert in result["alerts"]}


def forward_of(result: dict) -> dict:
    return alerts_by_name(result)["forward_stalls"]


# ---------------------------------------------------------------------------
# 汇总 / 顺序
# ---------------------------------------------------------------------------


def test_evaluate_returns_three_alerts_in_fixed_order(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    try:
        add_tool_span(store, span_key="a", idem="task-0001:1:draft.md")
    finally:
        store.close()
    control = write_chain(tmp_path / "audit.jsonl")
    review = write_chain(tmp_path / "review_audit.jsonl")
    run_dir = tmp_path / "run"
    make_dsh_run(run_dir)

    result = evaluate(
        db_path=tmp_path / "obs.db",
        control_audit=control,
        review_audit=review,
        run_dir=run_dir,
    )

    assert [alert["name"] for alert in result["alerts"]] == list(ALERT_ORDER)
    assert result["ok"] is True
    assert all(alert["ok"] is True for alert in result["alerts"])
    assert all(alert["value"] == 0 for alert in result["alerts"])
    assert result["checked_at"]
    assert "skipped" not in forward_of(result)["evidence"]


def test_evaluate_missing_db_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        evaluate(db_path=tmp_path / "nope.db")


# ---------------------------------------------------------------------------
# 红线 1：duplicate_side_effects
# ---------------------------------------------------------------------------


def test_duplicate_side_effects_hit_once(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    try:
        add_tool_span(store, span_key="a", idem="task-0001:1:draft.md")
        add_tool_span(store, span_key="b", idem="task-0001:1:draft.md")
    finally:
        store.close()

    result = evaluate(db_path=tmp_path / "obs.db")
    alert = alerts_by_name(result)["duplicate_side_effects"]

    assert alert["ok"] is False
    assert alert["value"] == 1
    assert alert["threshold"] == "== 0"
    pair = alert["evidence"]["duplicate_pairs"][0]
    assert pair["idempotency_key"] == "task-0001:1:draft.md"
    assert pair["trace_id"] == "tr-task-0001"
    assert len(pair["spans"]) == 2
    assert pair["dedup_hit"] == [False, False]
    assert result["ok"] is False


def test_duplicate_side_effects_dedup_hit_is_not_duplicate(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    try:
        add_tool_span(store, span_key="a", idem="task-0001:1:draft.md")
        add_tool_span(store, span_key="b", idem="task-0001:1:draft.md", dedup_hit=True)
    finally:
        store.close()

    alert = alerts_by_name(evaluate(db_path=tmp_path / "obs.db"))["duplicate_side_effects"]

    assert alert["ok"] is True
    assert alert["value"] == 0
    assert alert["evidence"]["duplicate_pairs_total"] == 0


def test_duplicate_side_effects_single_use_key_is_not_duplicate(tmp_path: Path) -> None:
    store = open_store(tmp_path)
    try:
        add_tool_span(store, span_key="a", idem="task-0001:1:draft.md")
        add_tool_span(store, span_key="b", idem="task-0001:2:final.md")
    finally:
        store.close()

    alert = alerts_by_name(evaluate(db_path=tmp_path / "obs.db"))["duplicate_side_effects"]

    assert alert["ok"] is True
    assert alert["value"] == 0
    assert alert["evidence"]["tool_spans_with_idempotency_key"] == 2


def test_duplicate_side_effects_ignores_step_spans(tmp_path: Path) -> None:
    """journal 的 step span 与 tool span 共用幂等键；只数 tool，不能把一次调用算成重复。"""
    store = open_store(tmp_path)
    try:
        for index in range(2):
            add_span(
                store,
                kind="step",
                key=f"step-{index}",
                name="scenario.write_artifact",
                attrs={"idempotency_key": "task-0001:1:draft.md"},
            )
        add_tool_span(store, span_key="tool", idem="task-0001:1:draft.md")
    finally:
        store.close()

    alert = alerts_by_name(evaluate(db_path=tmp_path / "obs.db"))["duplicate_side_effects"]

    assert alert["ok"] is True
    assert alert["value"] == 0
    assert alert["evidence"]["tool_spans"] == 1


def test_duplicate_side_effects_cross_trace_reuse_not_counted(tmp_path: Path) -> None:
    """同一幂等键在不同 trace（不同 run）各一次 → 不同执行，不算重复副作用。"""
    store = open_store(tmp_path)
    try:
        add_tool_span(store, span_key="a", idem="task-0001:1:draft.md", trace_id="tr-run-a-task-0001")
        add_tool_span(store, span_key="b", idem="task-0001:1:draft.md", trace_id="tr-run-b-task-0001")
    finally:
        store.close()

    alert = alerts_by_name(evaluate(db_path=tmp_path / "obs.db"))["duplicate_side_effects"]

    assert alert["ok"] is True
    assert alert["value"] == 0
    cross = alert["evidence"]["cross_trace_keys"]
    assert cross and cross[0]["idempotency_key"] == "task-0001:1:draft.md"
    assert len(cross[0]["trace_ids"]) == 2


# ---------------------------------------------------------------------------
# 红线 2：verify_chain
# ---------------------------------------------------------------------------


def test_verify_chain_ok_for_both_chains(tmp_path: Path) -> None:
    control = write_chain(tmp_path / "audit.jsonl")
    review = write_chain(tmp_path / "review_audit.jsonl")

    alert = alerts_by_name(
        evaluate(
            db_path=_empty_db(tmp_path),
            control_audit=control,
            review_audit=review,
        )
    )["verify_chain"]

    assert alert["ok"] is True
    assert alert["value"] == 0
    chains = {item["chain"]: item for item in alert["evidence"]["chains"]}
    assert set(chains) == {"control", "review"}
    assert chains["control"]["ok"] is True
    assert chains["control"]["first_broken_seq"] is None
    assert chains["control"]["path"] == str(control)


def test_verify_chain_reports_first_broken_seq(tmp_path: Path) -> None:
    broken = write_chain(tmp_path / "audit.jsonl", broken_at=2)
    review = write_chain(tmp_path / "review_audit.jsonl")

    alert = alerts_by_name(
        evaluate(
            db_path=_empty_db(tmp_path),
            control_audit=broken,
            review_audit=review,
        )
    )["verify_chain"]

    assert alert["ok"] is False
    assert alert["value"] == 1
    chains = {item["chain"]: item for item in alert["evidence"]["chains"]}
    assert chains["control"]["ok"] is False
    assert chains["control"]["first_broken_seq"] == 2
    assert chains["review"]["ok"] is True
    assert alert["evidence"]["failed_chains"] == ["control"]


def test_verify_chain_review_broken_only(tmp_path: Path) -> None:
    control = write_chain(tmp_path / "audit.jsonl")
    broken = write_chain(tmp_path / "review_audit.jsonl", broken_at=1)

    alert = alerts_by_name(
        evaluate(
            db_path=_empty_db(tmp_path),
            control_audit=control,
            review_audit=broken,
        )
    )["verify_chain"]

    assert alert["ok"] is False
    assert alert["value"] == 1
    chains = {item["chain"]: item for item in alert["evidence"]["chains"]}
    assert chains["review"]["first_broken_seq"] == 1
    assert chains["control"]["ok"] is True


def test_verify_chain_missing_files_marks_skip_not_pass(tmp_path: Path) -> None:
    alert = alerts_by_name(evaluate(db_path=_empty_db(tmp_path)))["verify_chain"]

    assert alert["ok"] is True  # 没有失败链
    assert alert["value"] == 0
    assert alert["evidence"]["skipped_chains"] == ["control", "review"]
    for item in alert["evidence"]["chains"]:
        assert item["skipped"] == "no chain file"
        assert item["path"] is None
    assert alert["evidence"]["note"]


def test_verify_chain_explicit_path_beats_report(tmp_path: Path) -> None:
    good = write_chain(tmp_path / "good-audit.jsonl")
    broken = write_chain(tmp_path / "broken-audit.jsonl", broken_at=2)
    review = write_chain(tmp_path / "review_audit.jsonl")
    report = write_report(tmp_path / "ingest-report.json", control=broken, review=review)

    alert = alerts_by_name(
        evaluate(
            db_path=_empty_db(tmp_path),
            report_path=report,
            control_audit=good,
        )
    )["verify_chain"]

    assert alert["ok"] is True
    chains = {item["chain"]: item for item in alert["evidence"]["chains"]}
    assert chains["control"]["path"] == str(good)
    assert chains["control"]["source"] == "explicit"
    assert chains["review"]["source"] == "report.chains"


def test_verify_chain_uses_report_chains_then_run_dir(tmp_path: Path) -> None:
    control = write_chain(tmp_path / "report-audit.jsonl", broken_at=3)
    review = write_chain(tmp_path / "report-review.jsonl")
    report = write_report(tmp_path / "ingest-report.json", control=control, review=review)

    from_report = alerts_by_name(
        evaluate(db_path=_empty_db(tmp_path), report_path=report)
    )["verify_chain"]
    assert from_report["ok"] is False
    assert from_report["evidence"]["chains"][0]["source"] == "report.chains"
    assert from_report["evidence"]["chains"][0]["first_broken_seq"] == 3

    run_dir = tmp_path / "run"
    write_chain(run_dir / "runtime" / "audit.jsonl")
    write_chain(run_dir / "runtime" / "review_audit.jsonl")
    from_run = alerts_by_name(
        evaluate(db_path=_empty_db(tmp_path), run_dir=run_dir)
    )["verify_chain"]
    assert from_run["ok"] is True
    assert from_run["evidence"]["chains"][0]["source"] == "run_dir.runtime"
    assert from_run["evidence"]["chains"][0]["path"].endswith("audit.jsonl")


# ---------------------------------------------------------------------------
# 红线 3：forward_stalls
# ---------------------------------------------------------------------------


def test_forward_stalls_skip_without_run_dir_is_not_pass(tmp_path: Path) -> None:
    alert = forward_of(evaluate(db_path=_empty_db(tmp_path)))

    assert alert["ok"] is True
    assert alert["value"] == 0
    assert alert["evidence"]["skipped"] == "no run_dir"
    assert "SKIP" in alert["evidence"]["note"]


def test_forward_stalls_hit_exit_code(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    make_dsh_run(run_dir, exit_code=1)

    alert = forward_of(evaluate(db_path=_empty_db(tmp_path), run_dir=run_dir))

    assert alert["ok"] is False
    assert alert["value"] == 1
    stall = alert["evidence"]["stalls"][0]
    assert stall["run"] == "task-0001"
    assert "exit_code=1" in stall["reasons"]


def test_forward_stalls_hit_timed_out(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    make_dsh_run(run_dir, timed_out=True)

    alert = forward_of(evaluate(db_path=_empty_db(tmp_path), run_dir=run_dir))

    assert alert["ok"] is False
    assert alert["value"] == 1
    assert "timed_out" in alert["evidence"]["stalls"][0]["reasons"]


def test_forward_stalls_hit_when_no_final_event(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    make_dsh_run(run_dir, final=False)

    alert = forward_of(evaluate(db_path=_empty_db(tmp_path), run_dir=run_dir))

    assert alert["ok"] is False
    assert alert["value"] == 1
    stall = alert["evidence"]["stalls"][0]
    assert stall["final_event"] is False
    assert "no_final_event" in stall["reasons"]


def test_forward_stalls_hit_when_no_event_stream(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    make_dsh_run(run_dir, write_events=False)

    alert = forward_of(evaluate(db_path=_empty_db(tmp_path), run_dir=run_dir))

    assert alert["ok"] is False
    assert "no_event_stream" in alert["evidence"]["stalls"][0]["reasons"]


def test_forward_stalls_pass_has_no_skip(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    make_dsh_run(run_dir, exit_code=0, timed_out=False, final=True)

    alert = forward_of(evaluate(db_path=_empty_db(tmp_path), run_dir=run_dir))

    assert alert["ok"] is True
    assert alert["value"] == 0
    assert alert["evidence"]["runs_total"] == 1
    assert alert["evidence"]["runs"][0]["final_event"] is True
    assert "skipped" not in alert["evidence"]


def test_forward_stalls_unreadable_meta_counts(tmp_path: Path) -> None:
    run_dir = tmp_path / "run"
    run = run_dir / "dsh" / "task-0001"
    run.mkdir(parents=True)
    (run / "meta.json").write_text("{not json", encoding="utf-8")

    alert = forward_of(evaluate(db_path=_empty_db(tmp_path), run_dir=run_dir))

    assert alert["ok"] is False
    assert "meta_unreadable" in alert["evidence"]["stalls"][0]["reasons"]


def test_forward_stalls_empty_meta_counts(tmp_path: Path) -> None:
    """空 meta.json（没有 exit_code）不能当成"正常结束"——缺证据按 FAIL 计。"""
    run_dir = tmp_path / "run"
    run = run_dir / "dsh" / "task-0001"
    run.mkdir(parents=True)
    (run / "meta.json").write_text("{}", encoding="utf-8")

    alert = forward_of(evaluate(db_path=_empty_db(tmp_path), run_dir=run_dir))

    assert alert["ok"] is False
    assert alert["value"] == 1
    assert "exit_code=None" in alert["evidence"]["stalls"][0]["reasons"]


# ---------------------------------------------------------------------------
# 观测 API：/obs/traces、/obs/traces/{id}、/obs/alerts
# ---------------------------------------------------------------------------


def _empty_db(tmp_path: Path) -> Path:
    """建一个空库（只为让 evaluate 有库可查），返回路径。"""
    path = tmp_path / "empty.db"
    store = ObsStore(path)
    store.close()
    return path


def _seeded_store(tmp_path: Path) -> ObsStore:
    """一棵最小七层树：task → http → step → tool，另有 llm / revision。"""
    store = ObsStore(tmp_path / "obs.db")
    task_id = add_span(
        store,
        kind="task",
        key="task",
        name="task-0001",
        start_ns=BASE_NS,
        end_ns=BASE_NS + 10 * SEC,
    )
    http_id = add_span(
        store,
        kind="http",
        key="http",
        name="POST /v1/scenarios/tasks/task-0001/revise",
        start_ns=BASE_NS + SEC,
        end_ns=BASE_NS + 9 * SEC,
        parent_span_id=task_id,
    )
    step_id = add_span(
        store,
        kind="step",
        key="step",
        name="scenario.write_artifact",
        start_ns=BASE_NS + 2 * SEC,
        end_ns=BASE_NS + 8 * SEC,
        parent_span_id=http_id,
    )
    add_span(
        store,
        kind="tool",
        key="tool",
        name="scenario.write_artifact",
        start_ns=BASE_NS + 3 * SEC,
        end_ns=BASE_NS + 4 * SEC,
        parent_span_id=step_id,
        attrs={"idempotency_key": "task-0001:1:draft.md"},
    )
    add_span(
        store,
        kind="llm",
        key="llm",
        name="llm",
        start_ns=BASE_NS + 5 * SEC,
        end_ns=BASE_NS + 6 * SEC,
        parent_span_id=http_id,
    )
    add_span(
        store,
        kind="revision",
        key="revision",
        name="revision.created",
        start_ns=BASE_NS + 7 * SEC,
        end_ns=BASE_NS + 7 * SEC,
        parent_span_id=http_id,
        attrs={"revision": 1, "source": "regenerate"},
    )
    return store


def count_tree_nodes(node: dict) -> int:
    return 1 + sum(count_tree_nodes(child) for child in node.get("children") or [])


def _client_for(db_path: Path, **kwargs) -> TestClient:
    app = FastAPI()
    app.include_router(make_router(db_path, **kwargs))
    return TestClient(app)


def test_api_traces_list(tmp_path: Path) -> None:
    store = _seeded_store(tmp_path)
    store.close()
    client = _client_for(tmp_path / "obs.db")

    payload = client.get("/obs/traces").json()

    assert payload["count"] == 1
    assert payload["total"] == 1
    trace = payload["traces"][0]
    for field in ("trace_id", "spans", "kinds", "start_ns", "end_ns", "duration_ms", "task_id"):
        assert field in trace
    assert trace["trace_id"] == "tr-task-0001"
    assert trace["task_id"] == "task-0001"
    assert trace["spans"] == 6
    assert trace["kinds"]["tool"] == 1
    assert trace["kinds"]["revision"] == 1
    assert trace["duration_ms"] == 10_000.0
    assert client.get("/obs/traces", params={"task_id": "task-0001"}).json()["count"] == 1
    assert client.get("/obs/traces", params={"task_id": "task-9999"}).json()["count"] == 0
    assert client.get("/obs/traces", params={"limit": 0}).status_code == 422


def test_api_trace_detail_tree_matches_store_counts(tmp_path: Path) -> None:
    store = _seeded_store(tmp_path)
    try:
        counts = store.counts()
    finally:
        store.close()
    client = _client_for(tmp_path / "obs.db")

    response = client.get("/obs/traces/tr-task-0001")
    assert response.status_code == 200
    payload = response.json()

    assert payload["trace_id"] == "tr-task-0001"
    tree = payload["tree"]
    assert tree["kind"] == "task"
    assert tree["children"], "七层树必须有子节点"
    assert count_tree_nodes(tree) == counts["spans"], "树节点数必须等于库里的 span 数（不丢节点）"
    assert payload["meta"]["spans"] == counts["spans"]
    assert payload["meta"]["nodes_in_tree"] == counts["spans"]
    assert payload["meta"]["layout"] == "time_containment"
    assert payload["meta"]["kinds_present"] == ["http", "task", "step", "tool", "llm", "revision"]
    kinds_in_tree = set()

    def walk(node: dict) -> None:
        kinds_in_tree.add(node["kind"])
        for child in node["children"]:
            walk(child)

    walk(tree)
    assert kinds_in_tree == set(payload["meta"]["kinds_present"])


def test_api_trace_not_found_returns_404(tmp_path: Path) -> None:
    store = _seeded_store(tmp_path)
    store.close()
    client = _client_for(tmp_path / "obs.db")

    response = client.get("/obs/traces/tr-does-not-exist")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "trace_not_found"


def test_api_make_router_rejects_missing_db(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        make_router(tmp_path / "missing.db")


def test_api_alerts_matches_evaluate(tmp_path: Path) -> None:
    store = _seeded_store(tmp_path)
    store.close()
    run_dir = tmp_path / "run"
    make_dsh_run(run_dir, exit_code=3)
    client = _client_for(tmp_path / "obs.db", run_dir=run_dir)

    payload = client.get("/obs/alerts").json()

    assert [alert["name"] for alert in payload["alerts"]] == list(ALERT_ORDER)
    assert payload["ok"] is False
    assert alerts_by_name(payload)["duplicate_side_effects"]["value"] == 0
    # 该 run_dir 没有 runtime/ 链文件 → verify_chain 记 SKIP，不是 FAIL
    verify = alerts_by_name(payload)["verify_chain"]
    assert verify["ok"] is True
    assert verify["evidence"]["skipped_chains"] == ["control", "review"]
    # DSH run 级前向停滞：exit_code=3 → 命中 1 次
    forward = alerts_by_name(payload)["forward_stalls"]
    assert forward["ok"] is False
    assert forward["value"] == 1
    assert "exit_code=3" in forward["evidence"]["stalls"][0]["reasons"]
    # 查询参数可覆盖启动时的 run_dir（换成健康 run → 该项回绿）
    healthy = tmp_path / "healthy"
    make_dsh_run(healthy, exit_code=0, timed_out=False, final=True)
    overridden = client.get("/obs/alerts", params={"run_dir": str(healthy)}).json()
    assert alerts_by_name(overridden)["forward_stalls"]["value"] == 0
