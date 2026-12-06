"""Prepare a shuffled old-topic A/B packet only after both immutable runs finished."""
from argparse import Namespace
from pathlib import Path
import argparse
import subprocess
import sys
import review

def main(load, final_name, other):
    evaluation=review.HERE
    root=evaluation.parent/"runtime/runs"
    old_plan=review.read(review.ROOT/"_s2advance_20261206/field/plan.json")
    expected=old_plan[f"cases{load}"]
    index=[]
    for label in ["old-base"+str(load),other or "old-rule"+str(load)]:
        wave=root/label
        assert review.read(wave/"launch.json")["cases"]==expected and review.read(wave/"end.json")["admitted"]==load
        assert (wave/"cases/binding.json").exists()
        audit=evaluation/(label+"-native.json")
        if not audit.exists():
            subprocess.run([sys.executable,"-B",str(evaluation/"audit_wave.py"),str(wave),str(audit)],check=True)
        meta=review.read(audit)
        assert meta["wave"]==label and len(meta["rows"])==load
        index.append(dict(label=label,load=load,path=str(wave.resolve()),cases=expected))
    path=evaluation/(final_name+"-index.json")
    if path.exists(): assert review.read(path)==index
    else:review.write(path,index)
    review.pack(Namespace(old=True,index=path,dest=evaluation/final_name))
    print("reviewer packet:",evaluation/final_name/"reviewer/packets.json")

if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("load",type=int,choices=[5,20])
    cli.add_argument("--other");cli.add_argument("--name")
    a=cli.parse_args()
    main(a.load,a.name or f"old-paired-{a.load}",a.other)
