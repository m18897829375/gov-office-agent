"""复核本演练的 6 版 S2、7 个文件及 2 个原生 DSH 会话；只读指定运行根。"""
from pathlib import Path
import argparse
import hashlib
import json
import sqlite3
import sys

PROJECT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(PROJECT / "harness-v1"), str(PROJECT / "harness-v1/src")]
from dsh.run_task import session_id_of
from scenarios.dsh_generator import revision_receipts, tool_results


def verify(runtime, task_id):
    receipts = {}
    sessions = []
    for path in sorted((runtime / "dsh").glob("*/meta.json")):
        meta = json.loads(path.read_bytes())
        if meta.get("business_task_id") != task_id:
            continue
        raw = (path.parent / "session.v4.jsonl").read_bytes().splitlines()
        events = [json.loads(line) for line in (path.parent / "events.jsonl").read_bytes().splitlines()]
        sid = session_id_of(events)
        assert sid == meta["session_id"] == json.loads(raw[0])["id"]
        assert meta["exit_code"] == 0 and not meta["timed_out"]
        for rev, (digest, replay) in revision_receipts(tool_results(events), task_id).items():
            if not replay:
                assert rev not in receipts
                receipts[rev] = (sid, digest)
        sessions.append({"session_id": sid, "stage": meta["stage"], "events": len(events)})
    results = []
    with sqlite3.connect((runtime / "review.db").as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM revisions WHERE task_id=? ORDER BY revision", (task_id,)).fetchall()
        task = db.execute("SELECT * FROM review_tasks WHERE id=?", (task_id,)).fetchone()
    assert [row["source"] for row in rows] == ["generated", "revised", "revised", "revised", "manual", "restored"]
    for row in rows:
        rev = row["revision"]
        digest = "sha256:" + hashlib.sha256((runtime / row["artifact_path"]).read_bytes()).hexdigest()
        assert digest == row["artifact_digest"]
        if rev in receipts:
            assert receipts[rev] == (row["dsh_session_id"], digest)
            origin = rev
        else:
            assert row["dsh_session_id"] is None
            origin = results[row["parent_revision"] - 1]["origin_revision"]
        results.append({"revision": rev, "source": row["source"], "origin_revision": origin,
                        "session_id": row["dsh_session_id"], "origin_session_id": receipts[origin][0], "sha256": digest})
    assert len(sessions) == 2 and set(receipts) == {1, 2, 3, 4}
    assert [r["origin_revision"] for r in results] == [1, 2, 3, 4, 4, 1]
    final_sha = "sha256:" + hashlib.sha256((runtime / task["final_artifact_path"]).read_bytes()).hexdigest()
    assert task["state"] == "final" and task["final_revision"] == 6
    assert final_sha == task["final_artifact_digest"] == results[-1]["sha256"]
    return {"task_id": task_id, "sessions": sessions, "revisions": results,
            "final": {"revision": 6, "origin_revision": 1, "sha256": final_sha}}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("runtime", type=Path)
    parser.add_argument("--task", default="task-0001")
    args = parser.parse_args()
    print(json.dumps(verify(args.runtime.resolve(), args.task), indent=2))
