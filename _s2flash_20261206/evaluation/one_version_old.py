"""Blind a single version across its two old-topic concurrency levels."""
from argparse import Namespace,ArgumentParser
from pathlib import Path
import subprocess
import sys
import review

def build(label):
    base=review.HERE.parent/"runtime/runs"
    plan=review.read(review.ROOT/"_s2advance_20261206/field/plan.json")
    index=[]
    for load in (5,20):
        wave=base/(label+str(load))
        ids=plan[f"cases{load}"]
        assert review.read(wave/"registered.json")["cases"]==review.read(wave/"launch.json")["cases"]==ids
        assert review.read(wave/"end.json")["admitted"]==load and (wave/"cases/binding.json").exists()
        index.append(dict(path=str(wave),label=label,load=load,cases=ids))
    location=review.HERE/(label+"-index.json")
    if not location.exists():review.write(location,index)
    else: assert review.read(location)==index
    review.pack(Namespace(old=True,index=location,dest=review.HERE/(label+"-mixed")))

if __name__=="__main__":
    parser=ArgumentParser()
    parser.add_argument("label",choices=["old-release","old-final","old-syntax","old-verified","old-handoff","old-record"])
    build(parser.parse_args().label)





