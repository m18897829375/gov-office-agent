"""Issue a blind packet only after reconciling the actual raw mechanical evidence."""
from argparse import ArgumentParser
from pathlib import Path
import subprocess
import sys
import review
from one_version_old import build

def check(label):
    out=review.HERE
    subprocess.run([sys.executable,"-B",str(out/"old_final_evidence.py"),"--label",label],check=True)
    report=review.read(out/(label+"-private-mechanical.json"))
    checklist=[]
    for g in report["inventory"]:
        n=g["planned"];a=g["areas"]
        rows=review.read(out/(g["wave"]+"-native.json"))["rows"]
        checks=dict(frozen_source=g["product_files_checked"]==681,
            admissions=a["bound_and_actor"]==n,
            native=a["native_session_identity"]==a["native_sessions"]>=n,
            safe_workspace=a["sandbox_modes"]=={"workspace-write":a["native_sessions"]},
            hash_receipt=a["unique_head_receipts"]==a["shown_head_in_db_and_disk"]==a["observed_bodies"],
            revisions=all(r["all_written_revisions_have_unique_native_receipts"] and r["audit_revisions_match"] for r in rows if r["revisions"]),
            review_audit=a["no_unrecorded_submit"] and a["actual_approvals"]==0,
            stream_args=a["native_calls"]==a["stream_json_equal"] and a["unknown_stream_calls"]==a["upstream_unparsed"]==0,
            http_boundary=a["http_link_closed"])
        checklist.append(dict(wave=g["wave"],checks=checks,passed=all(checks.values())))
    dest=out/(label+"-audit-checklist.json")
    if dest.exists():assert review.read(dest)==checklist
    else:review.write(dest,checklist)
    if not all(w["passed"] for w in checklist):raise RuntimeError("One or more audit checks requires review")
    build(label)

if __name__=="__main__":
    p=ArgumentParser();p.add_argument("label",choices=["old-verified","old-handoff","old-record"]);check(p.parse_args().label)


