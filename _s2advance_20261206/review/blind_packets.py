"""Prepare immutable blinded reading packets from recorded first-body events."""
from pathlib import Path
import argparse
import hashlib
import json

ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "_s2repair_20261205"

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

def first(folder):
    events = (folder / "timeline.jsonl").read_text("utf-8").splitlines()
    return next((e for s in events if (e := json.loads(s))["kind"] == "body"), {})

def collect_old():
    ledger = OLD / "qa/field-independent/day-20261206/final/ledger.jsonl"
    rows = [json.loads(s) for s in ledger.read_text("utf-8").splitlines()]
    for load in (5, 20):
        visible = [r for r in rows if r["cell"] == f"main-D-{load}" and r.get("body_s") is not None]
        # All held first bodies plus 2 visible ready controls per genre per level.
        chosen = [r for r in visible if r.get("ready_s") is None]
        ready = sorted((r for r in visible if r.get("ready_s") is not None),
                       key=lambda r: digest("e235-control:" + r["path"]))
        for genre in ("通知", "请示", "报告"):
            chosen.extend([r for r in ready if read(ROOT / r["path"] / "input.json")["doc_type"] == genre][:2])
        for row in chosen:
            yield ROOT / row["path"], {"load": load, "cell": row["cell"], "ready": row.get("ready_s") is not None}

def write(folder, rows):
    folder.mkdir(parents=True, exist_ok=False)
    packets, key = [], []
    for path, info in rows:
        event = first(path)
        identifier = digest("e235-review-v1:" + path.relative_to(ROOT).as_posix())[:12]
        packets.append(dict(id=identifier, material=read(path/"input.json"), draft=event.get("body")))
        key.append(dict(id=identifier, path=str(path), revision=event.get("rev"), **info))
    assert len({x["id"] for x in packets}) == len(packets)
    for name, value in [("packets", sorted(packets,key=lambda p:p["id"])), ("key", key)]:
        (folder/(name+".json")).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("destination", type=Path)
    parser.add_argument("--field", type=Path, help="New pilot root with per-case input.json and timeline.jsonl")
    parser.add_argument("--load", type=int, choices=(5,20), help="Pair the two completed waves of one size")
    args = parser.parse_args()
    rows = collect_old()
    if args.field is not None:
        live=args.field.resolve()
        mask=f"*-{args.load}/cases/*/input.json" if args.load else "*/cases/*/input.json"
        rows=[(f.parent,{"cell":f.parents[2].name}) for f in sorted(live.glob(mask))]
        assert all((case/"end.json").is_file() for case,_ in rows)
        if args.load:assert len(rows)==2*args.load
    write(args.destination, rows)
