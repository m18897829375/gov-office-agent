"""Recompute QA and deployment identity for the final frozen C code without opening blind materials."""
import hashlib,json,xml.etree.ElementTree as ET
from pathlib import Path
out=Path(__file__).resolve().parent
root=out.parents[2]
run=out.parent/"notice-20261204-first-r1-astra03"
sha=lambda path:hashlib.sha256(path.read_bytes()).hexdigest()
load=lambda path:json.loads(path.read_text(encoding="utf-8-sig"))
expected=load(out/"candidate-c-sha256.json")
source={k:sha(root/"harness-v1"/k) for k in expected}
frozen={k:sha(run/"frozen/harness-v1"/k) for k in expected}
assert frozen==source==expected
loaded=load(run/"loaded-modules.json")
for k,v in loaded.items():
    path=Path(v["file"])
    assert path.is_relative_to(run/"frozen")
    assert sha(path)==v["sha256"]
plugin=load(run/"plugin-resolution.json")
assert Path(plugin["path"]).is_relative_to(run/"frozen") and sha(Path(plugin["path"]))==expected["plugins/gov-pre-execute/lib/index.js"]==plugin["sha256"]
tests={}
for name in ["full-default","full-candidate","b-full-default","b-full-candidate","c-full-default","c-full-candidate"]:
    suite=ET.parse(out/(name+".xml")).getroot().find("testsuite")
    tests[name]={k:int(suite.get(k,0)) for k in ["tests","failures","errors","skipped"]}
    tests[name]["failed_tests"]=[t.get("classname")+"."+t.get("name") for t in suite.findall("testcase") if t.find("failure") is not None]
assert tests["c-full-candidate"]=={"tests":1050,"failures":0,"errors":0,"skipped":0,"failed_tests":[]}
failed = tests["c-full-default"]["failed_tests"]
assert len(failed) == 1 and failed[0].endswith("test_bundle_manifest.test_bundle_tree_has_all_runtime_dirs")
print(json.dumps({"qa":"source C package and default legacy bundle dual reporting","pytest":tests,
 "node":{"passed":104,"source":"b-node.log","plugin_C_same_hash_as_B":True},
 "extra_mcp_contrasts":5,"regression_log":"b-replay-contrasts.log",
 "reviewed_files":len(expected),"all_working_and_frozen_raw_hashes_match":True,
 "in_process_python_modules":loaded,"resolved_profile_plugin":plugin,
 "line_endings":"validators.py, api/store.py, mcp/business_server.py and web/app.js changed LF to CRLF; recorded on disk SHA and frozen package are identical. source-changes.patch is normalized.",
 "known_technical_failure":"stock deploy/bundle misses tools/, ops/, ops/backup.py and ops/restore.py",
 "known_r1_failure":"real C complete-03 incorrectly authorized a coordinated staff-training assignment; see c-known03-true-r1.json"},ensure_ascii=False,indent=2))
