"""Summarize per-wave observed and all-request metrics after independent raw audits."""
from collections import Counter
import importlib.util
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
spec=importlib.util.spec_from_file_location("evidence_utils",HERE/"review.py")
u=importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)

def report(files, combine_by_load=False):
    materials={c["id"]:c["sufficient"] for c in u.read(u.ROOT/"_s2repair_20261205/field/materials-v2.json")}
    materials.update({k:v["sufficient"] for k,v in u.read(u.SEALED/"truth.json").items()})
    reports=[]
    docs=[u.read(f) for f in files]
    if combine_by_load:
        by_load={}
        for doc in docs:
            for row in doc["rows"]:
                by_load.setdefault(row["load"],[]).append(row)
        docs=[dict(wave=f"{load}-way",rows=rows) for load,rows in sorted(by_load.items())]
    for j in docs:
        rows=j["rows"]
        for layer in ("all","sufficient","insufficient"):
            subset=[r for r in rows if layer=="all" or materials[r["case"]]==(layer=="sufficient")]
            calls=[c for r in subset for c in r["calls"]]
            seen=[r for r in subset if r["body"] is not None]
            out=dict(wave=j["wave"],stratum=layer,n=len(subset),submitted=sum(r["submitted"] for r in subset),
                     bound=sum(r["operation_bound"] for r in subset),actors=sum(r["matched_actor"] for r in subset),
                     http=dict(Counter(r["http"] for r in subset)),gen_error=dict(Counter(r["error"] for r in subset if r["error"])),
                     no_body=len(subset)-len(seen),head_receipted=sum(r["unique_head_receipt"] for r in seen),
                     pending_same_rev=sum(r["same_pending"] for r in subset),
                     all_versions_receipted=sum(r["revisions"]>0 and r["all_written_revisions_have_unique_native_receipts"] for r in subset),
                     held_notice_visible=sum(r["basis_notice_in_viewport"] is True for r in subset),
                     held_notice_dom=sum(r["basis_notice_in_dom"] is True for r in subset),
                     audit_revision_ok=sum(r["revisions"]>0 and r["audit_revisions_match"] for r in subset),
                     same_version_disk_and_dom=sum(r["same_body"] and r["disk_head"] for r in subset),
                     actual_submit=sum(1 for r in subset for _,_,a,_ in r["actions"] if a=="submit"),
                     actual_approved=sum(1 for r in subset for _,_,a,_ in r["actions"] if a=="approve"),
                     sessions=sum(len(r["native_sessions"]) for r in subset),native_calls=len(calls),
                     exact_upstream_call_id=sum(c["stream_matches"]==1 for c in calls),
                     same_args_json=sum(c["same_json"] and c["name_matches"] for c in calls),
                     same_args_bytes=sum(c["same_bytes"] and c["name_matches"] for c in calls))
            for k in ("visible","body","editable","ready"):
                v=[r[k] for r in subset]; good=[val for val in v if val is not None]
                out[k]=dict(n=len(good),within180=sum(val<=180 for val in good),observed_p50=u.quant(good,.5),
                            observed_p95=u.quant(good,.95),all_p50=u.quant(v,.5),all_p95=u.quant(v,.95))
            reports.append(out)
    return reports

if __name__=="__main__":
    u.write(Path(sys.argv[1]),report([Path(f) for f in sys.argv[2:]]))

