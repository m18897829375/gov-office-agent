"""Recompute local acceptance totals, installed package hashes and Word pagination."""
import hashlib
import json
import re
from pathlib import Path
import fitz


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parents[2]
BUNDLE = ROOT / "bundle-v1"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def verdict(log_name):
    log = (ROOT / log_name).read_text(encoding="utf-8-sig")
    assert re.search(r"EXIT_CODE=0\s*$", log), log_name
    return log


def recollect():
    report = {}
    checks = {}
    for filename in ("checksums.txt", "checksums-linux-cp311.txt", "checksums-linux-cp312.txt"):
        entries = (BUNDLE / filename).read_text(encoding="utf-8-sig").splitlines()
        for entry in entries:
            digest, rel = entry.split(maxsplit=1)
            path = BUNDLE / rel.strip().lstrip("*")
            assert sha256(path) == digest, path
        checks[filename] = len(entries)
    manifest = read_json(BUNDLE / "manifest.json")["components"]["tree"]
    mismatches = [row["path"] for row in manifest
                  if sha256(PROJECT / row["path"]) != row["sha256"]]
    report["bundle"] = {"profile_checksum_entries": checks, "tree_files": len(manifest),
                        "tree_fingerprint": read_json(BUNDLE / "BUILD-PROVENANCE.json")["tree_fingerprint"],
                        "working_source_differences": mismatches}
    log = verdict("pytest-final.log")
    report["python"] = {"passed": int(re.search(r"(\d+) passed", log).group(1)),
                        "warnings": int(re.search(r"(\d+) warnings", log).group(1)),
                        "failed": 0, "skipped": 0, "bundle": "bundle-v1"}
    assert not re.search(r"\d+ (?:failed|skipped|errors?)\b", log)
    report["node"] = {}
    for name, log_name in (("gov-pre-execute", "all-gov-pre-execute.log"),
                           ("gov-approval", "all-gov-approval.log"), ("gov-shared", "all-gov-shared-pass2.log")):
        log = verdict(log_name)
        total = int(re.search(r"ℹ tests (\d+)", log).group(1))
        passed = int(re.search(r"ℹ pass (\d+)", log).group(1))
        assert total == passed
        report["node"][name] = passed
    install = read_json(ROOT / "install-verify.json")
    assert install["passed"] and all(x["ok"] for x in install["checks"])
    report["install"] = {"checks_passed": len(install["checks"]), "verify": install["passed"]}
    verdict("installed-web-smoke.log")
    invalids = verdict("negative-inputs.log")
    assert "created_tasks=0" in invalids
    report["bad_inputs_returning_400"] = len(re.findall(r"^.+? 400 ", invalids, re.M))
    report["browser"] = {}
    for directory in ("review-fixture-s5pcyyfq", "review-fixture-_grmsgol"):
        s = read_json(ROOT / directory / "summary.json")
        assert {res["state"] for res in s["results"]} == {"approved", "rejected"}
        report["browser"][s["device"]] = {"decision_cases": len(s["results"]), "engine": s["engine"]}
    hist = ROOT / "historical-replay-qvybklu3"
    report["historical_dsh"] = read_json(hist / "summary.json")
    assert all(v["source_session"] for v in report["historical_dsh"]["results"].values())
    report["word_pages"] = {}
    for key, folder in (("short", hist), ("long", ROOT / "long-word-tftufphn")):
        assert read_json(folder / "rendered/word-check.json")["application"] == "Microsoft Word"
        with fitz.open(folder / "rendered/word-print.pdf") as doc:
            assert all(p.get_text().strip() for p in doc)
            report["word_pages"][key] = len(doc)
    report["gpu_observations"] = [json.loads(line) for line in
        (ROOT / "gpu-observations.jsonl").read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    report["physical_phone_checks"] = 0
    report["fresh_real_dsh_generations"] = 0
    return report


if __name__ == "__main__":
    result = recollect()
    (ROOT / "verified-results.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k not in ("historical_dsh", "gpu_observations")}, ensure_ascii=False))
