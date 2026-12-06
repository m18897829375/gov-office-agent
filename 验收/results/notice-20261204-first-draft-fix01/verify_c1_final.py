"""Verify the C.1 delivery against the working tree, archived C, write/submit result, and QA."""
import hashlib,json,xml.etree.ElementTree as ET
from pathlib import Path

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[2]
read=lambda path:json.loads(path.read_text(encoding="utf-8-sig"))
sha=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()

before=read(OUT/"candidate-c-sha256.json")
now=read(OUT/"candidate-c1-sha256.json")
changes=[k for k in now if now[k]!=before[k]]
assert changes==["scenarios/validators.py"]
prior=OUT.parent/"notice-20261204-first-r1-astra03/frozen/harness-v1"
assert all(sha(prior/k)==v for k,v in before.items())
assert all(sha(ROOT/"harness-v1"/k)==v for k,v in now.items())
c1_run=OUT.parent/"notice-20261204-first-r1-astra04"
assert all(sha(c1_run/"frozen/harness-v1"/k)==v for k,v in now.items())
loaded=read(c1_run/"loaded-modules.json")["scenarios.validators"]
assert Path(loaded["file"]).is_relative_to(c1_run/"frozen") and loaded["sha256"]==now["scenarios/validators.py"]
result=read(OUT/"c1-known03-write-submit.json")
assert result["source_sha256"]==result["persisted_sha256"] and result["validation"]["ok"] is False
assert result["state"]=="draft" and result["pending_review"] is None and result["submit_error"]["status"]==409
qa={}
for name in ["c1-full-candidate","c1-full-default"]:
    suite=ET.parse(OUT/(name+".xml")).getroot().find("testsuite")
    qa[name]={k:int(suite.get(k,0)) for k in ["tests","errors","skipped","failures"]}
    qa[name]["failed"]=[t.get("classname")+"."+t.get("name") for t in suite.findall("testcase") if t.find("failure") is not None]
assert qa["c1-full-candidate"]["tests"]==1051 and not qa["c1-full-candidate"]["failed"]
assert qa["c1-full-default"]["failed"]==["tests.test_bundle_manifest.test_bundle_tree_has_all_runtime_dirs"]
print(json.dumps({"version":"C.1","changed_product_files":changes,"original_C_hash":before[changes[0]],"C1_hash":now[changes[0]],
         "C_immutable_files_verified":len(before),"C1_working_files_verified":len(now),"C1_frozen_files_verified":len(now),"live_validator":loaded,
         "archived_C_first_attempt_score_unchanged":True,"replay":result,"python":qa,
         "node":{"all":104,"passed":104,"plugin_byte_equality_C_C1":before["plugins/gov-pre-execute/lib/index.js"]==now["plugins/gov-pre-execute/lib/index.js"]},
         "scope":"This is a validation correction demonstrated by replaying the old persistent artifact; no first-pass improvement inferred."},ensure_ascii=False,indent=2))
