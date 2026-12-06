"""Byte-identical paired replay with saved ordering, source hashes and clocks."""
import hashlib
import shutil
import sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
BASELINE=HERE.parent/"notice-20261204-run01"
sys.path.insert(0,str(BASELINE))
import replay
from replay import save
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
replay.OUT=HERE
replay.CASES=HERE/"cases"
replay.CASES.mkdir(exist_ok=True)
replay.BASE="http://127.0.0.1:3190"
paths=sorted((BASELINE/"cases").glob("*/input.json"))
manifest=[]
for p in paths:
    name=p.parent.name
    d=replay.CASES/name
    d.mkdir(exist_ok=True)
    for n in ("input.json","sources.json","reference-links.json"):
        if not (d/n).exists() and (p.parent/n).exists():shutil.copyfile(p.parent/n,d/n)
    assert sha(p)==sha(d/"input.json")
    manifest.append({"id":name,"original":str(p),"new":str(d/"input.json"),"sha256":sha(p)})
save(HERE/"input-pairs.json",manifest)
code=BASELINE.parents[2]/"harness-v1"
files=["scripts/web_server.py","scenarios/service.py","scenarios/dsh_generator.py","scenarios/validators.py","mcp/business_server.py","review/service.py","api/scenarios.py"]
def fingerprint():return {f:sha(code/f) for f in files}
if not (HERE/"code-start.json").exists():save(HERE/"code-start.json",fingerprint())
for entry in manifest:
    replay.run(entry["id"])
save(HERE/"code-end.json",fingerprint())

