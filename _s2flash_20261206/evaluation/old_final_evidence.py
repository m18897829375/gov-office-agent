"""Assemble private evidence for a paired old-topic run. Verdicts only come from a locked score."""
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json
import subprocess
import sys
import review
from summary_wave import report

def inventory(wave,out,release="release02"):
    prepared=review.read(wave/"prepared.json")
    seal=review.read(review.HERE.parent/"repair"/release/"seal.json")
    assert review.digest(Path(prepared["source_manifest"]).read_bytes())==prepared["source_sha256"]==seal["manifest_sha256"]
    if release=="release05": assert prepared["source_sha256"]=="633bf60ac554e8477c7c852d951033b5e65b4caf5338f03cf6ecc94157282d72"
    source=Path(prepared["source"])
    manifest=review.read(Path(prepared["source_manifest"]))
    for item,h in manifest.items():
        assert review.digest((source/item).read_bytes())==h
        active=prepared["active_files"].get(item.removeprefix("harness-v1/").replace("/","\\")) or prepared["active_files"].get(item.removeprefix("harness-v1/"))
        expected=active or h
        assert review.digest((wave/"work"/item).read_bytes())==expected,(item,expected)
    def artifacts(tool,suffix):
        dest=out/f"{wave.name}-{suffix}.json"
        if not dest.exists():
            subprocess.run([sys.executable,"-B",str(out/tool),str(wave),str(dest)],check=True)
        return dest
    evidence=artifacts("audit_wave.py","native")
    boundary=review.read(artifacts("http_boundary.py","boundary"))
    native=review.read(evidence)
    rows=native["rows"]
    assert len(rows)==native["count"] and all(r["submitted"] for r in rows)
    sessions=[s for r in rows for s in r["native_sessions"]]
    calls=[c for r in rows for c in r["calls"]]
    stage=Counter((r["terminal_state"] if "terminal_state" in r else r["state"]) for r in rows)
    return evidence,dict(wave=wave.name,source_seal=prepared["source_sha256"],product_files_checked=len(manifest),
        planned=native["count"],areas=dict(bound_and_actor=sum(r["operation_bound"] and r["matched_actor"] for r in rows),
        native_sessions=len(sessions),native_session_identity=sum(s["native"] and s["task"] and s["operation"] for s in sessions),
        sandbox_modes=dict(Counter(m for s in sessions for m in s["sandbox"])),approval_modes=dict(Counter(m for s in sessions for m in s["policy"])),
        observed_bodies=sum(r["body"] is not None for r in rows),shown_head_in_db_and_disk=sum(r["same_body"] and r["disk_head"] for r in rows),
        unique_head_receipts=sum(r["unique_head_receipt"] for r in rows),all_revisions_audited=sum(r["audit_revisions_match"] and bool(r["revisions"]) for r in rows),
        business_chain_events=native["business_chain_length"],review_chain_events=native["review_chain_length"],terminal_states=stage,
        no_unrecorded_submit=all(r["audit_submit_match"] for r in rows),actual_approvals=sum(a[2]=="approve" for r in rows for a in r["actions"]),
        upstream_stream_requests=native["all_relay_count"],upstream_status=native["http_status"],model_sets=native["model_sets"],
        upstream_done=native["stream_end"],upstream_unparsed=native["stream_unparsed"],native_calls=len(calls),
        stream_json_equal=sum(c["stream_matches"]==1 and c["same_json"] and c["name_matches"] for c in calls),
        unknown_stream_calls=native["stream_unmatched_calls"],http_link_closed=boundary["http_mutation_scope_exact"],
        write_stages=boundary["stage_counts"],write_http_receipts=boundary["native_http_receipts"]))
def main():
    parser=ArgumentParser();parser.add_argument("--score",type=Path)
    parser.add_argument("--label",choices=["old-final","old-syntax","old-verified","old-handoff","old-record"],default="old-final")
    args=parser.parse_args()
    out=review.HERE
    waves=[out.parent/"runtime/runs"/f"{args.label}{n}" for n in (5,20)]
    release={"old-final":"release02","old-syntax":"release03","old-verified":"release04","old-handoff":"release05","old-record":"release06"}[args.label]
    verified=[inventory(w,out,release) for w in waves]
    reportfile=out/(args.label+"-private-mechanical.json")
    result=dict(inventory=[g for _,g in verified],metrics=report([p for p,_ in verified]))
    if reportfile.exists(): assert review.read(reportfile)==json.loads(json.dumps(result))
    else:review.write(reportfile,result)
    if args.score:
        quality=review.read(args.score)
        assert len(quality["rows"])==25 and {Path(r["wave"]).resolve() for r in quality["rows"]}==set(waves)
        grouped=[]
        for group in quality["groups"]:
            rows=[r for r in quality["rows"] if r["load"]==group["load"] and (group["sufficient"] is None or r["sufficient"]==group["sufficient"])]
            issues=[]
            for r in rows:
                case=Path(r["wave"])/"cases"/r["case"]
                ui=review.read(case/"ui-evidence.json") if (case/"ui-evidence.json").exists() else {}
                issues.append(bool((ui.get("head_validation") or {}).get("issues")))
            grouped.append(dict(**group,
                faithful_sufficient_held_by_gate=sum(r["sufficient"] and r["verdict"]=="可送审" and r["ready"] is None and bool(r["body"] is not None) and issue for r,issue in zip(rows,issues)),
                quality_ready_within_180=sum(r["sufficient"] and r["verdict"]=="可送审" and r["ready"] is not None and r["ready"]<=180 for r in rows)))
        review.write(out/(args.label+"-private-quality.json"),dict(groups=grouped,score_sha256=review.digest(args.score.read_bytes())))
    print("verified paired evidence",sum(g["planned"] for _,g in verified))

if __name__=="__main__":main()






