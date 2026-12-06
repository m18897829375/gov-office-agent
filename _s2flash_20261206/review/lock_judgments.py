"""Expand reviewer IDs, validate coverage, then seal unkeyed judgments before scoring."""
import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path

parser=argparse.ArgumentParser()
parser.add_argument("packets",type=Path)
parser.add_argument("labels",type=Path,help="TSV rows: unique ID or prefix, verdict, evidence-based reason")
parser.add_argument("destination",type=Path)
args=parser.parse_args()
rows=json.loads(args.packets.read_bytes())
ids={r["id"] for r in rows}
chosen=set()
result=[]
for key,verdict,reason in csv.reader(args.labels.read_text(encoding="utf-8-sig").splitlines(),delimiter="\t"):
    match=[i for i in ids if i.startswith(key)]
    assert len(match)==1 and match[0] not in chosen,(key,match)
    assert verdict in ("可送审","须改稿","应补料") and reason.strip()
    chosen.add(match[0])
    result.append(dict(id=match[0],verdict=verdict,reason=reason))
assert chosen==ids,(chosen-ids,ids-chosen)
with args.destination.open("x",encoding="utf8") as f:
    json.dump(result,f,ensure_ascii=False,indent=2)
print("number",len(result),"sha256",sha256(args.destination.read_bytes()).hexdigest())
