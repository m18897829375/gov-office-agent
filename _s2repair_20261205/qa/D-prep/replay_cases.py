"""Replay frozen historical r1 bytes against a selected offline S2 validator."""
import hashlib
import json
from pathlib import Path
import sys

AREA = Path(__file__).resolve().parents[2]
ROOT = AREA.parent
RESULTS = ROOT / "验收" / "results"
sys.path.insert(0, str(AREA / sys.argv[1] / "harness-v1"))
sys.path.insert(0, str(AREA / sys.argv[1] / "harness-v1" / "src"))
from scenarios.validators import validate_s2


def sha(data):
    return hashlib.sha256(data).hexdigest()


cases = []
for folder, ids in [
    ("notice-20261204-complete01", ["complete-01", "complete-02", "complete-03"]),
    ("notice-20261204-first-r1-astra04", ["complete-01","complete-02","complete-03","blind-11","blind-12"]),
]:
    for index, case in enumerate(ids, 1):
        home = RESULTS / folder
        case_dir = home / "cases" / case
        data_path = case_dir / "input.json"
        if folder.endswith("complete01"):
            draft_path = home / "runtime" / "artifacts" / f"task-{index:04d}" / "r0001" / "draft.md"
        else:
            draft_path = case_dir / "first-persisted.md"
        raw = draft_path.read_bytes()
        body = raw.decode("utf8")
        data = json.loads(data_path.read_bytes())
        result = validate_s2(data, body, assemble=False, date_cn="", model_raw=body, request_id="offline")
        cases.append(dict(run=folder, case=case, input_path=str(data_path.relative_to(ROOT)), draft_path=str(draft_path.relative_to(ROOT)), input_sha256=sha(data_path.read_bytes()), draft_sha256=sha(raw), validation=result["validation"]))
print(json.dumps(cases, ensure_ascii=False, indent=2))
