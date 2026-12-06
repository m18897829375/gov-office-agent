"""Replay the sealed first drafts using the submit-time validator in two separate interpreters."""
from collections import Counter
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
EVALUATION = ROOT.parents[2] / "evaluation"
PACKETS = {
    "Flash/old": ("old-record-mixed", 25),
    "Flash/new": ("flash-release-new-mixed", 40),
    "Qwen/old": ("qwen/old-mixed", 25),
    "Qwen/new": ("qwen/new-mixed", 40),
}


def read(path):
    return json.loads(path.read_bytes())


def digest(value):
    return hashlib.sha256(value).hexdigest()


def write(name, value):
    with (ROOT / name).open("x", encoding="utf8") as dest:
        json.dump(value, dest, ensure_ascii=False, indent=2)


def evaluate(variant):
    release = ROOT if variant == "compat" else ROOT.parents[1] / "release06"
    harness = release / "candidate/harness-v1"
    sys.path[:0] = [str(harness), str(harness / "src"), str(harness / "tests")]
    from test_notice_first_draft import validate

    rows = {}
    for cohort, (folder, expected_count) in PACKETS.items():
        path = EVALUATION / folder
        public = path / "reviewer/packets.json"
        assert digest(public.read_bytes()) == read(path / "custodian/packet-sha256.json")
        packets = read(public)
        key = {v["id"]: v for v in read(path / "custodian/key.json")}
        scored = {v["id"]: v for v in read(path / "custodian/score.json")["rows"]}
        assert len(packets) == len(key) == len(scored) == expected_count
        corpus = []
        for p in packets:
            meta, judgment = key[p["id"]], scored[p["id"]]
            draft_sha = digest(p["draft"].encode())
            assert draft_sha == meta["draft_sha256"].removeprefix("sha256:")
            result = validate(p["input"], p["draft"], assemble=False)
            corpus.append({
                "id": p["id"], "case": meta["case"], "revision": meta["revision"],
                "wave": meta["wave"], "sufficient": meta["sufficient"], "verdict": judgment["verdict"],
                "draft_sha256": draft_sha, "result_draft_sha256": digest(result["draft_md"].encode()),
                "ok": result["validation"]["ok"], "issues": result["validation"]["issues"],
            })
        rows[cohort] = corpus
    write(variant + "-first-drafts.json", rows)


def compare():
    for variant in ("release06", "compat"):
        subprocess.run([sys.executable, "-B", __file__, variant], check=True)
    before, after = [read(ROOT / (v + "-first-drafts.json")) for v in ("release06", "compat")]
    counts = {}
    changes = []
    mutable = ("ok", "issues", "result_draft_sha256")
    for cohort, rows in before.items():
        counts[cohort] = dict(Counter(
            f"{a['ok']} -> {b['ok']}" for a, b in zip(rows, after[cohort], strict=True)
        ))
        for a, b in zip(rows, after[cohort], strict=True):
            assert all(a[k] == b[k] for k in a if k not in mutable)
            changed = {k: [a[k], b[k]] for k in mutable if a[k] != b[k]}
            if changed:
                changes.append({"cohort": cohort, "id": a["id"], "case": a["case"],
                                "verdict": a["verdict"], "changes": changed})
    result = {"count": sum(sum(c.values()) for c in counts.values()), "cohorts": counts, "changes": changes}
    assert result["count"] == 130
    write("first-draft-delta.json", result)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        evaluate(sys.argv[1])
    else:
        compare()
