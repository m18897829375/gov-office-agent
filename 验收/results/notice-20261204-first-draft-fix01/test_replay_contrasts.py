"""Contrast cases for r1 replay using the actual business MCP and ASGI gateway fixtures."""
from pathlib import Path
import sys

HARNESS = Path(__file__).resolve().parents[3] / "harness-v1"
sys.path[:0] = [str(HARNESS),str(HARNESS/"src"),str(HARNESS/"tests")]
import pytest
from test_business_mcp import server, bclient, brt, open_task, valid_s2_body


@pytest.mark.parametrize("change", ["content","output","different-session","manual-head","explicit-revision"])
def test_first_action_does_not_absorb_new_work(server,bclient,change):
    task_id = open_task(bclient,idem="new-work-" + change)
    tag={"session_id":"primary","call_id":f"{task_id}:r1"}
    first_args=dict(task_id=task_id,content=valid_s2_body(),_dsh=tag)
    assert server.biz_draft_write(**first_args)["revision"] == 1
    changed=dict(first_args)
    if change=="content":
        changed["content"] += "\n请核对现有资料。"
    elif change=="output":
        changed["output"]={"purpose":"不同输出"}
    elif change=="different-session":
        changed["_dsh"]=dict(tag,session_id="different")
    elif change=="explicit-revision":
        changed["revision"]=2
    elif change=="manual-head":
        result=server.biz_draft_write(task_id=task_id,content="人工核对稿。",source="manual")
        assert result["ok"] and result["revision"]==2
    result=server.biz_draft_write(**changed)
    assert result["ok"] and result["revision"]==(3 if change=="manual-head" else 2),result
