"""Verify every response and accountable failure against the frozen product path and exact inputs."""
from pathlib import Path
import hashlib
import json
import re
import sys
root=Path(__file__).resolve().parent
code=root/"frozen/harness-v1"
old=root.parent/"notice-20261204-run01"
sys.path.insert(0,str(old))
from replay import save
def read(p):return json.loads(p.read_text(encoding="utf-8-sig"))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
rows=[]
for d in [*sorted((root/"cases").iterdir()),root/"holdout/library-01"]:
    if not (d/"result.json").exists():continue
    res=read(d/"result.json")
    body=res["body"]
    if res["http"]==201:
        task=body["task_id"]
        session=read(d/"sessions.json")
        sid=next(s for s in session["items"] if s["stage"]=="initial")
        p=root/"runtime/dsh"/sid["label"]/"meta.json"
        detail=read(d/"detail.json")
        live=detail["input"]
        expected=read(d/"input.json")
        assert live==expected,(d.name,"stored input differs")
        variant=body.get("artifact") or {}
        artifact=root/"runtime"/(body.get("artifact_path") or variant.get("path") or detail["head"]["artifact_path"])
        content_sha=sha(artifact)
        head_sha=(body.get("artifact_digest") or variant.get("sha256") or detail["head"]["artifact_digest"]).removeprefix("sha256:")
        assert content_sha==head_sha,(d.name,content_sha,head_sha)
    else:
        msg=body.get("error",{}).get("message","")
        hit=re.search(r"evidence: (.+?meta.json)\)",msg)
        if not hit:raise RuntimeError((d.name,msg))
        p=Path(hit[1])
        content_sha=None
    m=read(p)
    assert Path(m["gov_dsh"]["repo"]).resolve()==code.resolve()
    assert Path(m["gov_dsh"]["home"]).resolve()==(code/"dsh/dsh-home").resolve()
    assert m["profile"]=="biz" and m["permission_mode"]=="workspace-write" and m["approval_policy"]=="ask"
    assert Path(m["cwd"]).resolve()==(root/"frozen").resolve()
    assert p.is_relative_to(root/"runtime/dsh") and m["session_id"]
    if d.name!="library-01":assert sha(d/"input.json")==sha(old/"cases"/d.name/"input.json")
    else:assert sha(d/"input.json")==read(d/"sources.json")["input_sha256"]
    rows.append({"case":d.name,"http":res["http"],"input_sha256":sha(d/"input.json"),"task":m["business_task_id"],"session":m["session_id"],"session_exit_code":m["exit_code"],"timeout":m["timed_out"],"meta":str(p),"artifact_sha256":content_sha,"profile":m["profile"],"dsh_home":m["dsh_home"],"mcp_server":str(code/"mcp/business_server.py"),"mcp_sha256":sha(code/"mcp/business_server.py"),"tools":m["tool_calls"]})
save(root/"verified-evidence.json",rows)
print("verified",len(rows))

