"""Seal source and evidence without altering a parent or an existing manifest."""
import difflib
import hashlib
import json
from pathlib import Path

base = Path(__file__).resolve().parent
parent = base / "D-entry"
candidate = base / "D-debug"
qa = base / "qa" / "D-debug"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


old = read(base / "qa/D/sha256.json")
new = read(qa / "sha256.json")
assert set(old) == set(new)
actual = {p.relative_to(candidate).as_posix() for p in candidate.rglob("*") if p.is_file()}
assert actual == set(new)
changed = {}
diff = []
for rel in sorted(old):
    assert digest(parent/rel) == old[rel] and digest(candidate/rel) == new[rel], rel
    if old[rel] == new[rel]:
        continue
    changed[rel] = {"D-entry":old[rel],"D-debug":new[rel]}
    diff.extend(difflib.unified_diff(
        (parent/rel).read_text("utf8").splitlines(),
        (candidate/rel).read_text("utf8").splitlines(),
        fromfile="D-entry/"+rel, tofile="D-debug/"+rel, lineterm=""))
write(qa/"changes.json",changed)
(qa/"changes.diff").write_text("\n".join(diff)+"\n",encoding="utf8")
assert len(changed)==4
evidence=read(base/"qa/D-debug-debug-probe.json")
assert evidence["raw_field34_chain"]=={"requested":24,"stored":[1,2],"conflicts":22}
assert evidence["semantic_negative_tests"]["cases_per_type"]==14
assert len(evidence["eight_archived_drafts"])==8
assert len(evidence["race_guard"])==3
files=["qa/D-debug/changes.diff","qa/D-debug/changes.json","qa/D-debug/sha256.json","qa/D/sha256.json","probe_debug.py","qa/D-entry-debug-probe.json","qa/D-debug-debug-probe.json","focused.py"]
write(qa/"seal.json",{"parent":"D-entry","files_in_candidate":len(new),"hashes":{name:digest(base/name) for name in files}})
