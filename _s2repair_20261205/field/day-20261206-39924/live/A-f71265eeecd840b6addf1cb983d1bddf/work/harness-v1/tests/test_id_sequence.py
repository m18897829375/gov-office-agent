"""T15 回归：ID 分配器持久化（崩溃/重启后不得回退造成主键冲突）。

缺陷回顾：`SeqIdGen` 是进程内计数器，重启后从 `tc-0001` 重来，插入与已落库的
`tool_calls.id` 冲突（`UNIQUE constraint failed`）。修复：`StateStore.id_sequence`
+ `StoreIdGen`（原子分配、跨进程持久、旧库播种）。
"""

from __future__ import annotations

import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from gov_harness.cli import build_runtime, make_ctx, run_replay
from gov_harness.models import FakeClock
from gov_harness.state import StateStore, StoreIdGen

CLOCK = FakeClock(datetime(2026, 11, 23, 21, 0, 0))


def _invoke(runtime, doc_id: str, task_id: str = "task-x"):
    ctx = make_ctx(runtime, task_id, role="clerk")
    return runtime.gateway.invoke("lab.read_doc", {"doc_id": doc_id}, ctx)


def test_id_persists_across_restart(tmp_path: Path) -> None:
    """复现脚本：同目录两次装配 runtime，第二次不得冲突。"""
    root = tmp_path / "restart"
    first = build_runtime(root)
    r1 = _invoke(first, "d1")
    first.close()

    second = build_runtime(root)
    r2 = _invoke(second, "d2")
    second.close()

    assert r1.tool_call_id == "tc-0001"
    assert r2.tool_call_id == "tc-0002", "重启后 ID 必须续接，不得回退到 tc-0001"
    assert r1.tool_call_id != r2.tool_call_id

    # 落库确实是两条不同主键
    raw = sqlite3.connect(root / "state.db")
    try:
        ids = [row[0] for row in raw.execute("SELECT id FROM tool_calls ORDER BY id")]
    finally:
        raw.close()
    assert ids == ["tc-0001", "tc-0002"]


def test_store_idgen_seeded_from_legacy(tmp_path: Path) -> None:
    """旧库（无 id_sequence、已有 tc-0007）打开后必须从 8 起，不得从 1 重来。"""
    root = tmp_path / "legacy"
    seeded = build_runtime(root)
    task_id = seeded.ids.new("task")
    seeded.store.create_task(task_id, "default", "clerk-01")
    _invoke(seeded, "d1", task_id)
    seeded.close()

    raw = sqlite3.connect(root / "state.db")
    try:
        raw.execute("UPDATE tool_calls SET id = 'tc-0007' WHERE id = 'tc-0001'")
        raw.execute("DELETE FROM id_sequence")  # 模拟 T15 之前的库
        raw.commit()
    finally:
        raw.close()

    reopened = build_runtime(root)
    try:
        assert reopened.store.id_sequence_state("tc") == 8
        assert reopened.ids.new("tc") == "tc-0008"
        assert reopened.ids.new("tc") == "tc-0009"
    finally:
        reopened.close()


def test_store_idgen_concurrent_unique(tmp_path: Path) -> None:
    """8 线程 × 20 次并发分配：全部唯一、无重复、无异常。"""
    store = StateStore(tmp_path / "conc" / "state.db", CLOCK)
    gen = StoreIdGen(store)
    results: list[str] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker() -> None:
        try:
            local = [gen.new("tc") for _ in range(20)]
        except BaseException as exc:  # noqa: BLE001 - 记录后由断言暴露
            with lock:
                errors.append(exc)
            return
        with lock:
            results.extend(local)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)
    store.close()

    assert not errors, f"并发分配出现异常: {errors[:1]}"
    assert len(results) == 160
    assert len(set(results)) == 160, "并发分配出现重复 ID"
    assert results[0].startswith("tc-")


def test_task_and_approval_sequences_persist(tmp_path: Path) -> None:
    """task / ap 两类序号同样持久化（不只 tc）。"""
    root = tmp_path / "kinds"
    first = build_runtime(root)
    task1 = first.ids.new("task")
    ap1 = first.ids.new("ap")
    first.close()

    second = build_runtime(root)
    task2 = second.ids.new("task")
    ap2 = second.ids.new("ap")
    second.close()

    assert (task1, task2) == ("task-0001", "task-0002")
    assert (ap1, ap2) == ("ap-0001", "ap-0002")


def test_explicit_seq_idgen_still_wins(tmp_path: Path) -> None:
    """向后兼容：显式注入 SeqIdGen 时仍用确定性计数器（单测依赖此行为）。"""
    from gov_harness.models import SeqIdGen

    root = tmp_path / "injected"
    rt = build_runtime(root, ids=SeqIdGen())
    try:
        assert rt.ids.new("tc") == "tc-0001"
        assert rt.ids.new("tc") == "tc-0002"
        # 注入的计数器不落库，所以持久化序号仍是 1（下个待分配）
        assert rt.store.id_sequence_state("tc") == 1
    finally:
        rt.close()


def test_replay_still_no_duplicate(tmp_path: Path) -> None:
    """既有崩溃重放语义不变：副作用恰好 1 次、重复副作用 0。"""
    summary = run_replay(tmp_path / "replay")
    assert summary["effect_count_after_crash"] == 1
    assert summary["effect_count_after_replay"] == 1
    assert summary["duplicate_side_effects"] == 0
    assert summary["audit_chain_ok"] is True
