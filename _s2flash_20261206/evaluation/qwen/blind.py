"""Publish old and new packets separately. Missing drafts remain in the full attempt key."""
from pathlib import Path
from argparse import ArgumentParser,Namespace
import subprocess
import sys
HERE=Path(__file__).resolve().parent;D=HERE.parent
sys.path.insert(0,str(D))
import review as u
from pooled import aggregate

def publish(kind):
    names=["old5","old20"] if kind=="old" else ["new5-1","new5-2","new5-3","new5-4","new20"]
    records=[];idx=[]
    src=u.read(u.SEALED/"truth.json") if kind=="new" else {v["id"]:v for v in u.read(u.ROOT/"_s2repair_20261205/field/materials-v2.json")}
    for name in names:
        paths=list((HERE/"runs"/name).glob("attempt-*/1-candidate-*/launch.json"));assert len(paths)==1,(name,paths)
        w=paths[0].parent
        assert (w/"cases/binding.json").is_file() and (w.parent/"complete.json").is_file()
        artifact=HERE/(name+"-audit.json")
        if not artifact.exists():
            subprocess.run([sys.executable,"-B",str(HERE/"audit.py"),str(w),str(artifact)],check=True)
        result=u.read(artifact);ids=u.read(w/"registered.json")["cases"]
        rows=result["case_rows"];assert [r["case"] for r in rows]==ids and result["wave"]==name
        records.extend(dict(r,sufficient=src[r["case"]]["sufficient"]) for r in rows)
        idx.append(dict(path=str(w.resolve()),cases=ids,load=len(ids),label="Qwen"))
    total=25 if kind=="old" else 40
    assert len(records)==total
    index=HERE/(kind+"-index.json")
    if index.exists():assert u.read(index)==idx
    else:u.write(index,idx)
    dest=HERE/(kind+"-mixed")
    u.pack(Namespace(old=kind=="old",index=index,dest=dest))
    assert len(u.read(dest/"custodian/key.json"))==total
    u.write(HERE/(kind+"-private-metrics.json"),aggregate(records))
if __name__=="__main__":
    p=ArgumentParser();p.add_argument("kind",choices=["old","new"]);publish(p.parse_args().kind)
