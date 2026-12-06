import difflib
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PARENT = ROOT.parents[1] / "release06"
EXPECTED_PARENT = "f5df53deb6f0fbf9e1ec9806617faba7c6152833e75eef806672e054f5218e3d"
CHANGED = ["harness-v1/scenarios/s2_claims.py", "harness-v1/scenarios/s2_handoff.py"]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files(root):
    return {p.relative_to(root).as_posix(): sha(p) for p in sorted(root.rglob("*")) if p.is_file()}


def save(name, data):
    with (ROOT / name).open("x", encoding="utf8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    old, new = PARENT / "candidate", ROOT / "candidate"
    parent_manifest = PARENT / "sha256.json"
    assert sha(parent_manifest) == EXPECTED_PARENT
    before = files(old)
    after = files(new)
    assert before == json.loads(parent_manifest.read_bytes()) and before.keys() == after.keys()
    assert sorted(k for k in before if before[k] != after[k]) == CHANGED
    patch = ROOT / "compat.diff"
    with patch.open("x", encoding="utf8", newline="") as handle:
        for name in CHANGED:
            handle.writelines(difflib.unified_diff(
                (old / name).read_text("utf8").splitlines(keepends=True),
                (new / name).read_text("utf8").splitlines(keepends=True),
                "release06/" + name, "compat/" + name,
            ))
    save("sha256.json", after)
    save("seal.json", {
        "files": len(after),
        "manifest_sha256": sha(ROOT / "sha256.json"),
        "parent_manifest_sha256": EXPECTED_PARENT,
        "changed": CHANGED,
        "patch_sha256": sha(patch),
    })
