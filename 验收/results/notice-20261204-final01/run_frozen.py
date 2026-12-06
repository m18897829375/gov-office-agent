"""Run the twenty previously submitted JSON inputs serially and then the preregistered browser holdout."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
here=Path(__file__).resolve().parent
base=here.parent/"notice-20261204-run01"
sys.path.insert(0,str(base))
import replay
from replay import save
replay.BASE="http://127.0.0.1:3193"
replay.CASES=here/"cases"
replay.OUT=here
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def verify():subprocess.run([sys.executable,str(here/"freeze.py"),"verify"],check=True)
verify()
pairs=[]
for p in sorted((base/"cases").glob("*/input.json")):
    d=replay.CASES/p.parent.name
    d.mkdir(exist_ok=True,parents=True)
    for n in ("input.json","sources.json","reference-links.json"):
        if (p.parent/n).is_file() and not (d/n).is_file():shutil.copyfile(p.parent/n,d/n)
    assert sha(p)==sha(d/"input.json")
    pairs.append({"case":d.name,"before":str(p),"after":str(d/"input.json"),"sha256":sha(p)})
assert len(pairs)==20
save(here/"input-pairs.json",pairs)
if len(sys.argv)>1 and sys.argv[1]=="prepare":sys.exit()
save(here/"batch-start.json",{"utc":dt.datetime.now(dt.timezone.utc).isoformat(),"code_sha256":sha(here/"frozen-files.json")})
for pair in pairs:
    replay.run(pair["case"])
env={**os.environ,"NOTICE_BASE":replay.BASE,"NOTICE_CASES":str(here/"holdout")}
subprocess.run([sys.executable,str(base/"workbench.py"),"library-01"],env=env,check=True)
verify()
save(here/"batch-end.json",{"utc":dt.datetime.now(dt.timezone.utc).isoformat(),"code_sha256":sha(here/"frozen-files.json")})

