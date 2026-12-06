"""Read and verify one finished Qwen wave in a fresh interpreter, without model access."""
import hashlib
import json
import sys
from pathlib import Path
import sqlite3
from contextlib import closing
HERE=Path(__file__).resolve().parent;E=HERE.parent
sys.path.insert(0,str(E))
from audit_wave import audit_chain,records,u
from causal_review import analyze

def validate(w):
    r=u.read(w/"registered.json");ids=r["cases"];rt=w/"runtime"
    prep=u.read(w/"prepared.json");gate=u.read(E.parent/"review/qwen-release.json")
    assert gate["new_gate_passed"] and prep["seal"]==gate["manifest_sha256"]
    assert u.digest(Path(prep["manifest"]).read_bytes())==prep["seal"]
    ok_material=u.sealed() if r["kind"]=="new" else {v["id"]:v["input"] for v in u.read(u.ROOT/"_s2repair_20261205/field/materials-v2.json")}
    assert ids==u.read(w/"launch.json")["cases"] and len(ids)==u.read(w/"end.json")["admitted"]
    pre=u.read(w/"preflight.json");post=u.read(w/"postflight.json")
    assert pre["same_pacer_config"] and post["same_pacer_config"] and pre["idle"]
    for key in ("pacer_pid","pacer_started","tunnel_pid","tunnel_started","model","vllm","ssh_port"):
        assert pre[key]==post[key]
    assert pre["gpu"][0].rsplit(",",1)[0]==post["gpu"][0].rsplit(",",1)[0] and pre["gpu"][1:]==post["gpu"][1:]
    assert pre["model"][0]["id"]=="moe-a3b" and "Qwen3-30B-A3B" in pre["model"][0]["root"]
    source=Path(prep["source"]);mf=u.read(Path(prep["manifest"]))
    for name,h in mf.items():
        file=w/"work"/name
        assert u.digest((source/name).read_bytes())==h
        if name.endswith("dsh/profile/cordis.patch.yml"):
            assert (source/name).read_bytes().replace(b"http://127.0.0.1:6017/v1",b"http://127.0.0.1:6020/v1")==file.read_bytes()
            assert u.digest(file.read_bytes())==prep["active_profile"]
        else:assert u.digest(file.read_bytes())==h
    audits=audit_chain(rt/"review_audit.jsonl");business=audit_chain(rt/"audit.jsonl")
    native=analyze(w/"cases",ids);cases=[]
    with closing(sqlite3.connect((rt/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
        for a in native:
            case=a["case"];task=a["task"];casepath=w/"cases"/case
            engine=u.read(casepath/"engine.json")
            assert engine["kind"]=="dsh" and engine["mock"] is False and Path(engine["dsh_home"])==w/"home"
            assert "moe-a3b" in engine["model"] and a["operation_bound"] and a["matched_actor_scope"]
            content,raw=u.record(dict(path=w,load=len(ids),label="Qwen"),case,ok_material[case])
            timeline=records(casepath/"timeline.jsonl")
            clicks=[v for v in timeline if v["kind"]=="submit"]
            assert raw["request_count"]==len(clicks)==1
            sessions=a["session_evidence"]
            assert sessions and all(s["native_session_matches"] and s["task_matches"] and s["operation_matches"] for s in sessions)
            b=u.first(timeline,"body")
            if b:
                assert a["disk_matches_db"] and a["dom_body_matches_head"] and a["operation_matched_unique_head_receipt"]
                assert b["session_id"] in [v["session"] for v in sessions]
            v=u.first(timeline,"visible_body")
            if v:assert b and (v["task_id"],v["rev"])==(task,b["rev"]) and v["viewport"]["visible"]
            actions=db.execute("select id,revision,action,state_after from reviews where task_id=? order by id",(task,)).fetchall()
            revs=db.execute("select revision,content_digest,dsh_session_id,artifact_path from revisions where task_id=?",(task,)).fetchall()
            for rev,d,sid,artifact in revs:
                assert a["native_revision_evidence"].get(rev)==[(d,sid)]
                assert "sha256:"+u.digest((rt/artifact).read_bytes())==d and any(e["task_id"]==task and e["kind"]=="revision.created" and e["fields"]["revision"]==rev and e["fields"]["content_digest"]==d for e in audits)
            for rid,rev,act,st in actions:
                assert act=="submit" and any(e["task_id"]==task and e["kind"]=="review.submitted" and e["fields"]["revision"]==rev and e["fields"]["review_id"]==rid for e in audits)
            raw.update(task=task,visible=(v["ms"]-clicks[0]["ms"])/1000 if v else None,actions=actions,same_pending=a["same_revision_pending"],
                sessions=len(sessions),http=a["http_status"],generation_error=a["generation_error_code"],revisions=len(revs),unique_receipt=a["operation_matched_unique_head_receipt"],source=u.digest((casepath/"input.json").read_bytes()))
            cases.append(raw)
    jobs=u.read(w/"pacer-jobs.json")
    return dict(wave=r["name"],kind=r["kind"],count=len(ids),route=prep["pacer"],model=pre["model"],pacer_jobs=len(jobs),
                pacer_released=sum(bool(j["release_ts"]) and j["path"].endswith("/chat/completions") for j in jobs),business_audit_entries=len(business),
                review_audit_entries=len(audits),case_rows=cases)
if __name__=="__main__":
    result=validate(Path(sys.argv[1]).resolve());u.write(Path(sys.argv[2]),result);print("verified",result["count"])
