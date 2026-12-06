"""Conservative per-request outcome attribution for explicitly insufficient reference cases."""
import collections,json,sys
from pathlib import Path
from functools import lru_cache
from dayaudit import read
from audit import complete_tool_results
here=Path(__file__).resolve().parent;day=here.parents[2]/"field/day-20261206-39924";meta={x["id"]:x for x in read(here.parents[2]/"field/materials-v2.json")}
@lru_cache(maxsize=None)
def attempts(rt):
 out=collections.defaultdict(list)
 for p in (rt/"dsh").glob("*/meta.json"):
  try:
   m=read(p);ev=[json.loads(l) for l in p.with_name("events.jsonl").read_text(encoding="utf8").splitlines() if l]
   calls={v.get("callId"):v.get("input",{}) for v in ev if v.get("type")=="tool_call"}
   for r in complete_tool_results(ev,p.with_name("session.v4.jsonl")):
    if not r.get("tool","").endswith("biz_draft_submit"):continue
    a=calls.get(r["call_id"],{});b=r.get("payload")
    if not isinstance(a,dict) or not isinstance(b,dict) or a.get("task_id")!=m.get("business_task_id"):continue
    err=b.get("error") or {};out[a["task_id"]].append({"sid":m.get("session_id"),"call":r["call_id"],"requested_revision":a.get("revision"),"ok":b.get("ok"),"http":err.get("status") or b.get("http_status"),"reason":str(err.get("message",""))[:200]})
  except (ValueError,OSError):continue
 return out
def main(snapshot):
 rows=[json.loads(l) for l in (snapshot/"ledger.jsonl").read_text(encoding="utf8").splitlines()];ocr=read(snapshot/"screen-labels.json") if (snapshot/"screen-labels.json").exists() else []
 screen={i["screenshot"]:i for i in ocr};out=[];numbers=collections.defaultdict(collections.Counter)
 for r in rows:
  if not r.get("completed_wave") or not r["cell"].startswith("diagnostic-"):continue
  f=Path(r["path"]);bus=read(Path(read(f.parents[1]/"binding.json")["prepared"])/"prepared.json");rt=Path(bus["runtime"])
  d=read(f/"detail.json")["task"] if (f/"detail.json").exists() else {};h=d.get("head") or {};v=h.get("validation") or {};issues=v.get("issues") or []
  suff=meta[r["case_id"]]["sufficient"];stratum=meta[r["case_id"]]["stratum"];ready=r.get("ready_s") is not None;bod=r.get("body_s") is not None;edit=r.get("editable_s") is not None
  msgs=[x.get("message","") for x in issues if x.get("field")=="basis"]
  marked=any("依据待补" in m for m in msgs)
  first_body=next((e for e in map(json.loads,(f/"timeline.jsonl").read_text(encoding="utf8").splitlines()) if e["kind"]=="body"),{})
  dom_marker=bod and "依据待补" in first_body.get("body","")
  sr=screen.get(str((f/"screen.png").resolve()),{})
  reported=attempts(rt).get(r.get("task_id"),[]);blocked=any(str(a["http"])=="409" and a["requested_revision"]==h.get("revision") for a in reported)
  if not suff:
   if ready:cat="insufficient_ready"
   elif not bod:cat="no_visible_draft"
   elif edit and marked and not d.get("pending_review"):
    if dom_marker:cat="editable_label_in_captured_dom_body"
    elif sr.get("explicit_basis_label"):cat="editable_label_screen_verified"
    else:cat="editable_same_version_basis_note_in_response"
   else:cat="visible_other_gate_or_missing_label"
  else:
   cat="ready_content_requires_fact_review" if ready else "no_visible_draft" if not bod else "visible_blocked_review_reason"
  key=r["cell"]+"/"+stratum;numbers[key][cat]+=1
  out.append({"cell":r["cell"],"case":r["case_id"],"stratum":stratum,"sufficient":suff,"state":d.get("state"),"natively_validated":v.get("ok"),"body":bod,"editable":edit,"ready":ready,"backend":r.get("backend_s") is not None,"http":r["http"],"classification":cat,"basis_messages":msgs,"submission_evidence":reported,"same_revision_submit_409":blocked,"screenshot_marker":sr.get("explicit_basis_label"),"dom_body_marker":dom_marker,"evidence":str(f)})
 (snapshot/"diagnostic-categories.json").write_text(json.dumps({"counts":numbers,"rows":out},ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":main(Path(sys.argv[1]))
