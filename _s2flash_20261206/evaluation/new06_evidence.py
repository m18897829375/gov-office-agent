"""Audit five new Flash waves, verify sealed materials, aggregate by level, then issue a blind packet."""
from argparse import Namespace
import json
from pathlib import Path
import sys
import review
from old_final_evidence import inventory
from second_gate_packet import build
from summary_wave import report

D=review.HERE
R=D.parent/"runtime/runs"
def save(path,data):
    if path.is_file(): assert review.read(path)==json.loads(json.dumps(data))
    else:review.write(path,data)
def main():
    sealed=review.sealed()
    gate=review.read(D.parent/"review/old-gate.json")
    assert gate["old_gate_passed"] and gate["manifest_sha256"]=="f5df53deb6f0fbf9e1ec9806617faba7c6152833e75eef806672e054f5218e3d"
    assert gate["new_materials_sha256"]==review.digest((review.SEALED/"materials.json").read_bytes())
    assert gate["new_runner_sha256"]==review.digest((review.SEALED/"runner.json").read_bytes())
    plan=review.read(review.SEALED/"waves.json")
    paths=[R/f"new06-five{i}" for i in range(1,5)]+[R/"new06-twenty"]
    files=[];inventory_rows=[];exceptions=[]
    for path,ids in zip(paths,plan["five"]+plan["twenty"],strict=True):
        assert review.read(path/"registered.json")["cases"]==review.read(path/"launch.json")["cases"]==ids
        assert review.read(path/"end.json")["admitted"]==len(ids) and review.read(path/"prepared.json")["source_sha256"]==gate["manifest_sha256"]
        for case in ids: assert review.read(path/"cases"/case/"input.json")==sealed[case]
        file,summary=inventory(path,D,"release06")
        assert summary["planned"]==len(ids)
        rows=review.read(file)["rows"]
        checks=summary["areas"]
        for row in rows:
            if row["body"] is not None:
                assert row["operation_bound"] and row["matched_actor"] and row["unique_head_receipt"] and row["same_body"] and row["disk_head"]
                assert row["audit_revisions_match"] and row["audit_submit_match"] and row["all_written_revisions_have_unique_native_receipts"]
        if checks["native_calls"]!=checks["stream_json_equal"] or checks["unknown_stream_calls"] or checks["upstream_unparsed"]:
            exceptions.append(dict(wave=path.name,kind="stream provenance gap"))
        if not checks["http_link_closed"]: exceptions.append(dict(wave=path.name,kind="HTTP boundary evidence gap"))
        files.append(file);inventory_rows.append(summary)
    levels=report(files,combine_by_load=True)
    assert sorted(g["n"] for g in levels if g["stratum"]=="all")==[20,20]
    save(D/"new06-private-mechanical.json",dict(inventory=inventory_rows,by_load=levels,by_wave=report(files),exceptions=exceptions))
    build(Namespace(waves=paths,label="flash-release"))
    packet=D/"flash-release-new-mixed"
    key=review.read(packet/"custodian/key.json");texts=review.read(packet/"reviewer/packets.json")
    assert len(key)==40 and {x["id"] for x in texts}=={x["id"] for x in key if x["body"] is not None}
    assert len({(r["case"],r["load"]) for r in key})==40 and all(set(t)=={"id","input","draft"} for t in texts)
    print("verified all 40 planned rows, blinded",len(texts),"drafts")
if __name__=="__main__":main()
