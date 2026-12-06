"""SQLite/NDJSON concurrency and restart boundaries, using real local files."""
from concurrent.futures import ThreadPoolExecutor
import json
import multiprocessing
import os
from pathlib import Path
import sqlite3
from threading import Barrier

import pytest

from gov_harness.journal import JournalError, SqliteJournalStore
from gov_harness.models import JournalPhase, SystemClock, content_digest
from gov_harness.state import StateStore


def open_store(root):
    clock = SystemClock()
    store = StateStore(root / "state.db", clock)
    return store, SqliteJournalStore(store, root / "journal.ndjson", clock)


def lines(root):
    return [json.loads(row) for row in (root / "journal.ndjson").read_bytes().splitlines()]


def verify(root, count):
    file_events = lines(root)
    with sqlite3.connect(root / "state.db") as db:
        events = [json.loads(row[0]) for row in db.execute("select line from journal_event order by id")]
        metadata = list(db.execute("select id,task_id,step,phase,payload_digest from journal order by id"))
    assert events == file_events
    assert [e["id"] for e in events] == list(range(1, count + 1))
    assert [(e["id"], e["task_id"], e["step"], e["phase"], content_digest(e["payload"]))
            for e in events] == metadata


def work(root, index, barrier):
    store, journal = open_store(root)
    try:
        barrier.wait(timeout=60)
        payload = {"call_id": str(index), "filename": f"{index}.txt"}
        journal.record("t", index, JournalPhase.BEGIN, payload)
        with (root / payload["filename"]).open("x", encoding="utf8") as fh:
            fh.write(str(index))
        assert (root / payload["filename"]).read_text() == str(index)
        journal.record("t", index, JournalPhase.COMMIT, payload)
    finally:
        store.close()


@pytest.mark.parametrize("width", [5, 20])
@pytest.mark.parametrize("processes", [False, True], ids=["thread","process"])
def test_parallel_file_steps(tmp_path, width, processes):
    store, _ = open_store(tmp_path)
    store.close()
    if processes:
        context = multiprocessing.get_context("spawn")
        barrier = context.Barrier(width)
        workers = [context.Process(target=work, args=(tmp_path, i, barrier)) for i in range(width)]
        try:
            for child in workers:
                child.start()
            for child in workers:
                child.join(90)
            assert [child.exitcode for child in workers] == [0] * width
        finally:
            for child in workers:
                if child.is_alive():
                    child.terminate()
                    child.join()
    else:
        barrier = Barrier(width)
        with ThreadPoolExecutor(width) as pool:
            futures = [pool.submit(work, tmp_path, i, barrier) for i in range(width)]
            for future in futures:
                future.result()
    verify(tmp_path, width * 2)
    assert sorted(int(p.read_text()) for p in tmp_path.glob("*.txt")) == list(range(width))


def crash(root, boundary):
    _, journal = open_store(root)
    if boundary == "after_sql":
        journal.drain = lambda: os._exit(73)
    else:
        fsync = os.fsync
        def exit_after_flush(fd):
            fsync(fd)
            os._exit(74)
        os.fsync = exit_after_flush
    journal.record("t", 1, JournalPhase.BEGIN, {"call_id": "same", "value": "测试"})


@pytest.mark.parametrize("boundary,code", [("after_sql", 73), ("after_fsync", 74)])
def test_restart_at_commit_boundaries(tmp_path, boundary, code):
    child = multiprocessing.get_context("spawn").Process(target=crash, args=(tmp_path, boundary))
    child.start()
    child.join(30)
    assert child.exitcode == code
    store, journal = open_store(tmp_path)
    try:
        entry = journal.record("t", 1, JournalPhase.BEGIN, {"call_id": "same", "value": "测试"})
        assert entry.id == 1
        with pytest.raises(JournalError, match="previous=.*incoming="):
            journal.record("t", 1, JournalPhase.BEGIN, {"call_id": "same", "value": "另一次"})
        verify(tmp_path, 1)
    finally:
        store.close()


def test_anonymous_calls_are_independent(tmp_path):
    store, journal = open_store(tmp_path)
    try:
        for phase in [JournalPhase.BEGIN, JournalPhase.BEGIN, JournalPhase.COMMIT]:
            journal.record("t", 1, phase, {})
        verify(tmp_path, 3)
        assert [e.id for e in journal.plan("t").pending_entries] == [2]
    finally:
        store.close()


@pytest.mark.parametrize("tail", ["missing", "partial", "ahead", "corrupt"])
def test_tail_discrepancies(tmp_path, tail):
    store, journal = open_store(tmp_path)
    for n in range(3):
        journal.record("t", n, JournalPhase.BEGIN, {"call_id": str(n), "value": "非ASCII"})
    original = journal.path.read_bytes()
    store.close()
    prefix = original[:original.rindex(b"\n", 0, -1) + 1]
    damaged = {"missing": prefix, "partial": original[:-5], "ahead": original + b'{"id":4}\n',
               "corrupt": prefix + b'{"wrong":'}[tail]
    journal.path.write_bytes(damaged)
    if tail in {"ahead", "corrupt"}:
        with pytest.raises(JournalError, match="ahead|divergent partial"):
            open_store(tmp_path)
        assert journal.path.read_bytes() == damaged
    else:
        reopened, journal = open_store(tmp_path)
        assert journal.path.read_bytes() == original
        verify(tmp_path, 3)
        reopened.close()


@pytest.mark.parametrize("mismatch", [False, True])
def test_legacy_backfill(tmp_path, mismatch):
    payload = {"call_id": "old"}
    event = dict(id=1, task_id="old-task", step=2, phase="begin", payload=payload,
                 digest=content_digest(payload), created_at="2026-10-01T09:00:00")
    original = (json.dumps(event, ensure_ascii=False, sort_keys=True) + "\r\n").encode()
    (tmp_path / "journal.ndjson").write_bytes(original)
    with sqlite3.connect(tmp_path / "state.db") as db:
        db.execute("create table journal(id integer primary key,task_id text,step integer,"
                   " phase text,payload_digest text,created_at datetime)")
        db.execute("insert into journal values(1,'old-task',2,'begin',?,?)",
                   ("bad" if mismatch else event["digest"], "2026-10-01 09:00:01"))
    if mismatch:
        with pytest.raises(JournalError, match="metadata differs"):
            open_store(tmp_path)
        assert (tmp_path / "journal.ndjson").read_bytes() == original
        return
    store, journal = open_store(tmp_path)
    assert journal.record("old-task", 2, JournalPhase.BEGIN, payload).id == 1
    assert journal.path.read_bytes() == original
    journal.path.write_bytes(original[:-3])
    journal.drain()
    assert journal.path.read_bytes() == original
    journal.record("old-task", 2, JournalPhase.COMMIT, payload)
    verify(tmp_path, 2)
    store.close()

@pytest.mark.parametrize("after_projection", [False, True])
def test_gateway_restart_after_verified_effect(tmp_path, monkeypatch, after_projection):
    from gov_harness.cli import approve_always, build_runtime, make_ctx

    class Interrupted(Exception):
        pass

    root = tmp_path / "rt"
    rt = build_runtime(root)
    task = rt.ids.new("task")
    rt.store.create_task(task, "default", "reviewer")
    original = rt.journal.record

    def interrupt(task_id, step, phase, payload):
        if phase is JournalPhase.COMMIT and not after_projection:
            raise Interrupted()
        receipt = original(task_id, step, phase, payload)
        if phase is JournalPhase.COMMIT:
            raise Interrupted()
        return receipt

    monkeypatch.setattr(rt.journal, "record", interrupt)
    ctx = make_ctx(rt, task, role="reviewer", approver=approve_always())
    try:
        with pytest.raises(Interrupted):
            rt.gateway.invoke("lab.write_record", {"record_id": "once", "text": "verified"}, ctx)
        assert rt.world.record_count() == 1
    finally:
        rt.close()
    reopened = build_runtime(root)
    try:
        resumed = reopened.gateway.resume(task)
        assert len(resumed) == int(not after_projection)
        assert reopened.world.record_count() == 1
        assert reopened.gateway.resume(task) == []
        begin, commit = reopened.journal.entries(task)
        assert begin.payload["idempotency_key"] == commit.payload["idempotency_key"]
        assert reopened.store.list_tool_calls()[0]["status"] == "committed"
    finally:
        reopened.close()

def test_parallel_retry_of_one_receipt(tmp_path):
    store, journal = open_store(tmp_path)
    barrier = Barrier(20)

    def retry(_):
        barrier.wait(timeout=30)
        return journal.record("t", 3, JournalPhase.BEGIN, {"call_id": "shared"}).id

    try:
        with ThreadPoolExecutor(20) as pool:
            assert list(pool.map(retry, range(20))) == [1] * 20
        verify(tmp_path, 1)
    finally:
        store.close()

def test_legacy_duplicate_begin_keeps_both_receipts(tmp_path):
    store, journal = open_store(tmp_path)
    begin = journal.record("t", 1, JournalPhase.BEGIN, {"call_id": "legacy"}).to_dict()
    store.close()
    with sqlite3.connect(tmp_path / "state.db") as db:
        db.execute("delete from journal_event")
        db.execute("delete from journal_projection")
        db.execute("insert into journal select 2,task_id,step,phase,payload_digest,created_at from journal where id=1")
    with journal.path.open("ab") as fh:
        fh.write(json.dumps({**begin, "id": 2}).encode() + b"\n")
    store, migrated = open_store(tmp_path)
    try:
        assert [e.id for e in migrated.plan("t").pending_entries] == [1]
        assert migrated.record("t", 1, JournalPhase.BEGIN, {"call_id": "legacy"}).id == 1
        migrated.record("t", 1, JournalPhase.COMMIT, {"call_id": "legacy"})
        verify(tmp_path, 3)
        assert not migrated.plan("t").has_pending
    finally:
        store.close()
