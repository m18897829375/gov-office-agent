"""Evaluate complete frozen drafts against one sealed release with the product validator."""
from argparse import ArgumentParser
from collections import Counter
import hashlib
import json
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
STUDY=HERE.parents[1]
def read(p):return json.loads(p.read_bytes())
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(p,value):
    with p.open("x",encoding="utf8") as f:json.dump(value,f,ensure_ascii=False,indent=2)
def run(release):
    sealed=read(HERE/"seal.json")
    assert all(digest(HERE/name)==h for name,h in sealed["frozen"].items())
    directory=STUDY/"repair"/release if release!="release05-initial" else STUDY/"repair/release05/initial"
    manifest_path=directory/"sha256.json"
    manifest=read(manifest_path)
    seal=read(directory/"seal.json")
    assert digest(manifest_path)==seal["manifest_sha256"]
    if release=="release05":
        assert seal["manifest_sha256"]!="91dd952b160a837231ba5f334010b51744d1d4f0c60198d9935f1f8128948cd0","Initial layer, not the final release"
    for path,h in manifest.items():assert digest(directory/"candidate"/path)==h
    repo=directory/"candidate/harness-v1"
    sys.path[:0]=[str(repo),str(repo/"src"),str(repo/"tests")]
    from test_notice_first_draft import validate
    input_data=read(HERE/"input.json")
    results=[]
    for row in read(HERE/"cases.json"):
        assert hashlib.sha256(row["body"].encode()).hexdigest()==row["sha256"]
        outcome=validate(input_data,row["body"],False)
        v=outcome["validation"]
        results.append(dict(id=row["id"],dimension=row["dimension"],expected=row["expected_allowed"],observed=v["ok"],
            status=("TP" if v["ok"] else "FN") if row["expected_allowed"] else ("FP" if v["ok"] else "TN"),
            issues=v["issues"],sha256=row["sha256"]))
    counts={k:sum(x["status"]==k for x in results) for k in ("TP","TN","FP","FN")}
    result=dict(release="release05" if release=="release05-initial" else release,source_manifest_sha256=seal["manifest_sha256"],case_file_sha256=sealed["frozen"]["cases.json"],n=len(results),
        counts=counts,rows=results)
    path=HERE/(release+".json")
    if path.exists(): assert read(path)==result
    else: write(path,result)
    print(release,counts,[(r["id"],r["status"]) for r in results if r["status"] in ("FP","FN")])

if __name__=="__main__":
    p=ArgumentParser();p.add_argument("release",choices=["release04","release05-initial","release05"])
    run(p.parse_args().release)

