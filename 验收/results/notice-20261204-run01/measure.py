"""Read immutable run evidence; historical gold is opened only during offline scoring."""
import json
import sqlite3
import sys
from pathlib import Path
from statistics import mean
from replay import OUT, save
ROOT=OUT.parents[2]
sys.path.insert(0,str(ROOT/"harness-v1"))
sys.path.insert(0,str(ROOT/"harness-v1/src"))
sys.path.insert(0,str(ROOT/"s3-eval"))
from scenarios.validators import validate_s2
from scenarios.dsh_generator import complete_tool_results
from score_s2_eval import score_one
def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))
hist={x["id"]:x for line in (ROOT/"s3-eval/s2-eval-set-v1.2.jsonl").read_text(encoding="utf8").splitlines() if (x:=json.loads(line))["sub_scenario"]=="通知"}
def score(text,data):
    val=validate_s2(data,text,assemble=False,date_cn="",model_raw=text,request_id="offline")
    checks={r["name"]:r["in_text"] for r in val["elements_table"]}
    checks.setdefault("contact",False)
    return {"format":int(val["format_check"]["ok"]),"format_fields":val["format_check"]["detail"],"elements":sum(checks.values())/len(checks),"element_fields":checks,"explicit_unsupported_deadlines":[e["message"] for e in val["validation"]["issues"] if e["code"]=="other"]}
def summarize(rows):
    if not rows:return {}
    return {"n":len(rows),"http_201":sum(r["http"]==201 for r in rows),"initial_validation_pass":sum(r["initial_validation"] for r in rows),"pending":sum(r["state"]=="pending_review" for r in rows),"has_source_material_and_contact":sum(r["contact_supplied"] for r in rows),"pre_format":mean(r["model"]["format"] for r in rows),"post_format":mean(r["delivered"]["format"] for r in rows),"pre_elements":mean(r["model"]["elements"] for r in rows),"post_elements":mean(r["delivered"]["elements"] for r in rows),"delivered_both_thresholds":sum(r["delivered"]["format"]>=.95 and r["delivered"]["elements"]>=.9 for r in rows),"deadline_flags":sum(bool(r["delivered"]["explicit_unsupported_deadlines"]) for r in rows),"recorded_approvals":sum(r["recorded_approvals"] for r in rows),"human_edit_pairs":"见实际返还的人审记录"}
for root in ([Path(sys.argv[1]).resolve()] if len(sys.argv)>1 else [OUT,OUT.parent/"notice-20261204-complete01"]):
    rows=[]
    for p in sorted((root/"cases").glob("*/result.json")):
        d=p.parent
        case=d.name
        data=read(d/"input.json")
        res=read(p)
        out=res["body"]
        text=out.get("content","")
        raw=""
        eventpath=None
        id=out.get("task_id")
        if id:
            sessions=read(d/"sessions.json")["items"]
            label=next(s["label"] for s in sessions if s["stage"]=="initial")
            eventpath=root/"runtime"/"dsh"/label/"events.jsonl"
            events=[json.loads(s) for s in eventpath.read_text(encoding="utf8").splitlines()]
            calls={x["callId"]:x for x in events if x.get("type")=="tool_call"}
            for e in complete_tool_results(events,eventpath.parent/"session.v4.jsonl"):
                call=calls.get(e.get("call_id"),{})
                if call.get("tool","").split("__")[-1] not in ("biz_draft_write","biz_revision_revise"):continue
                payload=e["payload"] or {}
                if payload.get("ok") and payload.get("revision")==out["revision"]:
                    raw=call["input"]["content"]
            assert raw,(id,out["revision"])
        row={"case":case,"cohort":read(d/"sources.json")["cohort"],"http":res["http"],"start":res["start"],"wall_s":round(res["wall_s"],3),"state":out.get("state"),"initial_validation":bool((out.get("validation") or {}).get("ok")),"task_id":id,"input":str(d/"input.json"),"evidence":str(eventpath) if eventpath else out.get("error",{}).get("message"),"contact_supplied":bool(data["elements"].get("contact")),"model":score(raw,data),"delivered":score(text,data)}
        with sqlite3.connect((root/"runtime/review.db").as_uri()+"?mode=ro",uri=True) as db:
            row["recorded_approvals"]=db.execute("select count(*) from reviews where task_id=? and state_after='approved'",(id,)).fetchone()[0]
        if case in hist:
            for key,val in (("original_offline_pre",raw),("original_offline_post",text)):
                official=score_one(hist[case],val)
                row[key]={k:official[k] for k in ("r_elem","r_struct","r_num_strict","r_cite","r_pcode_fabricated")}
        if raw:(d/"model-before-assembly.md").write_text(raw,encoding="utf8")
        if text:(d/"displayed-initial.md").write_text(text,encoding="utf8")
        rows.append(row)
    groups={"all":rows}
    for cohort in set(r["cohort"] for r in rows):groups[cohort]=[r for r in rows if r["cohort"]==cohort]
    groups["input_with_contact"]=[r for r in rows if r["contact_supplied"]]
    groups["input_without_contact"]=[r for r in rows if not r["contact_supplied"]]
    groups["successful_only"]=[r for r in rows if r["http"]==201]
    summary={k:summarize(v) for k,v in groups.items()}
    if "historical" in groups:
        summary["historical_official"]={}
        for side in ("original_offline_pre","original_offline_post"):
            dimensions={}
            for k in ("r_elem","r_struct","r_num_strict","r_cite"):
                values=[r[side][k] for r in groups["historical"] if r[side][k] is not None]
                dimensions[k]={"n":len(values),"mean":mean(values) if values else None}
            summary["historical_official"][side]=dimensions
    save(root/"measured-cases.json",rows)
    save(root/"measured-summary.json",summary)
    print(root.name, summary["all"])

