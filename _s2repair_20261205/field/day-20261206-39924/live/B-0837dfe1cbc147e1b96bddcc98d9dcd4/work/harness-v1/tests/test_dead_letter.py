"""死信队列（T21）：入队 / 列表 / 解决 / 幂等与持久化。"""

from __future__ import annotations

from pathlib import Path

import pytest

from gov_harness.state import StateStore


def _store(rt) -> StateStore:
    return rt.store


def test_enqueue_returns_sequential_ids(rt, task) -> None:
    store = _store(rt)
    first = store.enqueue_dead_letter(
        task_id=task, step=1, tool="lab.write_record", reason="verify_failed", payload_digest="sha256:a"
    )
    second = store.enqueue_dead_letter(
        task_id=task, step=2, tool="lab.write_record", reason="timeout", payload_digest="sha256:b"
    )
    assert first == "dl-0001"
    assert second == "dl-0002"


def test_list_and_get_dead_letter(rt, task) -> None:
    store = _store(rt)
    dl_id = store.enqueue_dead_letter(
        task_id=task, step=1, tool="lab.write_record", reason="boom", payload_digest="sha256:c"
    )
    rows = store.list_dead_letters()
    assert [r["id"] for r in rows] == [dl_id]
    assert rows[0]["status"] == "open"
    assert rows[0]["task_id"] == task
    assert store.dead_letter_count("open") == 1
    assert store.dead_letter_count("resolved") == 0
    assert store.get_dead_letter(dl_id)["reason"] == "boom"


def test_resolve_dead_letter_appends_resolution(rt, task) -> None:
    store = _store(rt)
    dl_id = store.enqueue_dead_letter(
        task_id=task, step=1, tool="lab.write_record", reason="boom", payload_digest="sha256:d"
    )
    store.resolve_dead_letter(dl_id, "已人工删除残留记录")
    row = store.get_dead_letter(dl_id)
    assert row["status"] == "resolved"
    assert "resolution=已人工删除残留记录" in row["reason"]
    assert store.dead_letter_count("open") == 0
    assert store.dead_letter_count("resolved") == 1


def test_resolve_twice_rejected(rt, task) -> None:
    store = _store(rt)
    dl_id = store.enqueue_dead_letter(
        task_id=task, step=1, tool="lab.write_record", reason="boom", payload_digest="sha256:e"
    )
    store.resolve_dead_letter(dl_id, "first")
    with pytest.raises(ValueError):
        store.resolve_dead_letter(dl_id, "second")


def test_resolve_unknown_id_raises(rt) -> None:
    with pytest.raises(KeyError):
        rt.store.resolve_dead_letter("dl-9999", "x")


def test_resolve_requires_non_empty_resolution(rt, task) -> None:
    store = _store(rt)
    dl_id = store.enqueue_dead_letter(
        task_id=task, step=1, tool="lab.write_record", reason="boom", payload_digest="sha256:f"
    )
    with pytest.raises(ValueError):
        store.resolve_dead_letter(dl_id, "   ")


def test_dead_letters_persist_across_reopen(rt, task, tmp_path: Path) -> None:
    store = _store(rt)
    dl_id = store.enqueue_dead_letter(
        task_id=task, step=1, tool="lab.write_record", reason="persist", payload_digest="sha256:g"
    )
    db = Path(rt.root) / "state.db"
    store.close()
    reopened = StateStore(db, rt.clock)
    try:
        rows = reopened.list_dead_letters("open")
        assert [r["id"] for r in rows] == [dl_id]
        # 重开后新 id 不得与已有主键冲突（T15 的 id_sequence 播种）
        assert reopened.enqueue_dead_letter(
            task_id=task, step=2, tool="lab.write_record", reason="again", payload_digest="sha256:h"
        ) == "dl-0002"
    finally:
        reopened.close()
