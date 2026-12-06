"""Rebuild each version's deployment bundle and run the frozen full QA programs.

Invoke once per candidate in the exclusive window agreed with field staff.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

base = Path(__file__).resolve().parent
frozen = base.parent
sys.path.insert(0,str(frozen))
import qa_versions
import qa_bundle


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def copy_checked(src,dst,digest):
    if sha(src) != digest:
        raise ValueError("Source hash mismatch: "+str(src))
    dst.parent.mkdir(exist_ok=True,parents=True)
    shutil.copyfile(src,dst)
    if sha(dst) != digest:
        raise ValueError("Copy hash mismatch: "+str(dst))


def summary(path):
    cases = {}
    for t in ET.parse(path).iter("testcase"):
        status = next((tag for tag in ("failure","error","skipped") if t.find(tag) is not None),"pass")
        cases[t.attrib["classname"]+"::"+t.attrib["name"]] = status
    return cases


def run(v,tag):
    started=datetime.now().astimezone().isoformat()
    out=base/"qa"/"release-formal"/v/tag
    out.mkdir(parents=True,exist_ok=False)
    scratch=Path(tempfile.mkdtemp(prefix="s2q-"))
    # Share only the already sealed read-only fixtures used by the original QA runner.
    import _winapi
    _winapi.CreateJunction(str(frozen/"shared"),str(scratch/"shared"))
    for k in tuple(os.environ):
        if k.startswith(("GOV_","DSH_","BIZ_","DEEPSEEK_","OPENAI_","ANTHROPIC_","S2_BENCH_","AGENT_EVAL_")):
            os.environ.pop(k,None)
    os.environ.update(PYTHONDONTWRITEBYTECODE="1",PYTHONUTF8="1",PIP_NO_INDEX="1")
    key=v[0] if v.endswith("-entry") else v
    manifest=json.loads((base/"qa"/key/"sha256.json").read_bytes())
    for rel,digest in manifest.items():
        copy_checked(base/v/rel,scratch/v/rel,digest)
    historical=json.loads((base/"qa/D-debug3/historical-assets.json").read_bytes())
    for rel,row in historical.items():
        origin=frozen/v[0]/rel
        copy_checked(origin,scratch/v/rel,row["sha256"])
        manifest[rel]=row["sha256"]
    qa_versions.area=scratch
    qa_bundle.area=scratch
    qa_versions.write(scratch/"qa"/v/"sha256.json",manifest)
    info={"started":started,"scratch":str(scratch),"source_manifest_sha256":sha(base/"qa"/key/"sha256.json"),
          "frozen_runner_sha256":{n:sha(frozen/n) for n in ("qa_versions.py","qa_bundle.py")}}
    qa_versions.write(out/"started.json",info)
    build=qa_bundle.main(v,"build")
    for name in ("build.log","pytest.log","pytest.xml","exit-codes.json"):
        p=scratch/"qa"/v/"build"/name
        if p.exists():shutil.copyfile(p,out/("bundle-"+name))
    if build:
        raise RuntimeError("Candidate deployment bundle checks failed: "+str(out))
    test_exit=qa_versions.run(v,"formal")
    for name in ("pytest.log","pytest.xml","setup-home.log","node.log","web-syntax.log","exit-codes.json"):
        shutil.copyfile(scratch/"qa"/v/"formal"/name,out/name)
    cases=summary(out/"pytest.xml")
    baseline=summary(frozen/"qa"/v[0]/"formal/pytest.xml")
    result={**info,"ended":datetime.now().astimezone().isoformat(),"exit":test_exit,
            "bundle_exit":build,"status_counts":{s:list(cases.values()).count(s) for s in set(cases.values())},
            "failures":[k for k,s in cases.items() if s in ("failure","error")],
            "new_or_changed_vs_frozen_parent":{k:[baseline.get(k),cases.get(k)] for k in sorted(set(cases)|set(baseline)) if baseline.get(k)!=cases.get(k)}}
    qa_versions.write(out/"results.json",result)
    print(json.dumps(result,ensure_ascii=False))
    return test_exit


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("version",choices=("C-entry","D-entry","D-debug","D-debug2","D-debug3","D-debug4"))
    parser.add_argument("tag")
    args=parser.parse_args()
    sys.exit(run(args.version,args.tag))
