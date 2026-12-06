"""Use the stable public inputs that exposed the missing-contact and invented-deadline behaviors."""
from pathlib import Path
import shutil
import sys
here=Path(__file__).resolve().parent
old=here.parent/"notice-20261204-run01"
sys.path.insert(0,str(old))
import replay
replay.OUT=here
replay.BASE="http://127.0.0.1:3192"
replay.CASES=here/"cases"
for case in ("new-02","new-01"):
    d=replay.CASES/case
    d.mkdir(parents=True,exist_ok=True)
    for name in ("input.json","sources.json"):
        if not (d/name).exists():shutil.copyfile(old/"cases"/case/name,d/name)
    replay.run(case)

