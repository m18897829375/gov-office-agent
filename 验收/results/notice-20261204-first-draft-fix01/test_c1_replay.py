"""Replay the exact disclosed C r1 via MCP write and submit, in a fresh isolated business store."""
import hashlib,json
from pathlib import Path
import sys

OUT=Path(__file__).resolve().parent
HV=OUT.parents[2]/"harness-v1"
sys.path[:0]=[str(HV),str(HV/"src"),str(HV/"tests")]
from test_business_mcp import server, bclient, brt, open_task, bearer


def test_old_r1_is_written_unchanged_and_held_on_submit(server,brt,bclient):
    source=OUT.parent/"notice-20261204-first-r1-astra03"
    input_data=json.loads((source/"cases/complete-03/input.json").read_text(encoding="utf8"))
    old=(source/"runtime/artifacts/task-0003/r0001/draft.md").read_bytes()
    task_id=open_task(bclient,input_data=input_data,idem="c1-regression-r1")
    tag={"session_id":"known-r1-replay","call_id":f"{task_id}:r1"}
    wrote=server.biz_draft_write(task_id=task_id,content=old.decode("utf8"),revision=1,assemble=True,_dsh=tag)
    assert wrote["ok"] and wrote["revision"]==1
    persisted=(brt.root/wrote["artifact"]["path"]).read_bytes()
    assert persisted==old
    assert wrote["validation"]["ok"] is False and any(i["field"]=="training" for i in wrote["validation"]["issues"])
    submitted=server.biz_draft_submit(task_id=task_id,_dsh=tag)
    assert not submitted["ok"] and submitted["error"]["status"]==409,submitted
    view=bclient.get(f"/v1/scenarios/tasks/{task_id}",headers=bearer("clerk-key")).json()
    assert view["state"]=="draft" and view["current_revision"]==1 and view["pending_review"] is None
    (OUT/"c1-known03-write-submit.json").write_text(json.dumps({
        "scope":"exact archived C complete-03 artifact, MCP + isolated service + actual gateway; no new generation",
        "source_sha256":hashlib.sha256(old).hexdigest(),"persisted_sha256":hashlib.sha256(persisted).hexdigest(),
        "revision":1,"validation":wrote["validation"],"state":view["state"],"pending_review":view["pending_review"],
        "submit_error":submitted["error"]},ensure_ascii=False,indent=2),encoding="utf8")
