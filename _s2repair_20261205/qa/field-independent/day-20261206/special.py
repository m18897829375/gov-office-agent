from pathlib import Path
import json,sys
from dayaudit import stats,read
here=Path(__file__).resolve().parent;day=here.parents[2]/"field/day-20261206-39924"
def run(snapshot):
 ledger=[json.loads(l) for l in (snapshot/"ledger.jsonl").read_text(encoding="utf8").splitlines()];out=[]
 for cell in sorted((*((day/"live-results").glob("meeting-*")),*((day/"live-results").glob("backlog-*")))):
  phase=[];total=[];pacer=[]
  for wave in sorted(cell.iterdir()):
   if not wave.is_dir() or not (wave/"end.json").exists():continue
   rr=[r for r in ledger if r["wave"]==wave.name and r.get("completed_wave")]
   if not rr:continue
   launch=read(wave/"launch.json");total.extend(rr);pf=wave/"pacer.jsonl"
   if pf.exists():pacer.extend(json.loads(l) for l in pf.read_text(encoding="utf8").splitlines() if l.strip())
   phase.append({"wave":wave.name,"submit_ms":min(r["submitted_ms"] for r in rr),"launch":launch,"metrics":stats(rr)})
  for ph in phase:
   before=[s for s in pacer if s.get("pacer") and s["ms"]<=ph["submit_ms"]]
   if before:
    nearest=max(before,key=lambda s:s["ms"]);ph["pacer_before"]={k:nearest["pacer"].get(k) for k in ("in_flight","queue_depth","effective_max_in_flight")};ph["lag_before_ms"]=ph["submit_ms"]-nearest["ms"]
   active=sum(r["submitted_ms"]<ph["submit_ms"]<(r["submitted_ms"]+1000*r["http_s"]) for r in total if r.get("http_s") is not None)
   ph["prior_observed_http_requests"]=active
  if total:
   ev=sorted([(r["submitted_ms"],1) for r in total]+[(r["submitted_ms"]+1000*r["http_s"],-1) for r in total if r.get("http_s") is not None]);active=peak=0
   for _,v in ev:active+=v;peak=max(active,peak)
   out.append({"cell":cell.name,"metrics_total":stats(total),"observed_peak_unreturned_http":peak,"phases":phase})
 (snapshot/"special-trajectory.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":run(Path(sys.argv[1]))
