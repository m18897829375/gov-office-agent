"""Offline plan check by default. The explicit run command uses the live registered E235 route."""
import argparse
import asyncio
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import time

HERE=Path(__file__).resolve().parent
STUDY=HERE.parents[1]
ROOT=HERE.parents[2]
FIELD=ROOT/"_s2advance_20261206/field"
HISTORY=ROOT/"_s2repair_20261205/field"

def read(path):
    return json.loads(path.read_bytes())

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def create(path,value):
    with path.open("x",encoding="utf8") as file: json.dump(value,file,ensure_ascii=False,indent=2)

def registered():
    plan=read(HERE/"plan.json")
    assert digest(FIELD/"plan.json")==plan["old_plan"]
    assert digest(HERE/"viewport.js")==digest(FIELD/"viewport.js")==plan["observer"]
    old=HISTORY/"materials-v2.json";new=HERE.parent/"sealed/runner.json"
    assert digest(old)==plan["old_materials"] and digest(new)==plan["new_materials"]
    old_plan=read(FIELD/"plan.json")
    material={kind:{r["id"]:r for r in read(path)} for kind,path in [("old",old),("new",new)]}
    waves=[]
    for w in plan["waves"]:
        k=w["kind"];n=w["load"];start=w["offset"]
        ids=old_plan[f"cases{n}"] if k=="old" else list(material[k])[start:start+n]
        assert len(ids)==len(set(ids))==n
        waves.append(dict(**w,cases=ids,source=plan[k+"_materials"]))
    assert len(waves)==7 and sum(w["load"] for w in waves)==plan["planned"]==65
    return plan,waves,material

def load_runner():
    spec=importlib.util.spec_from_file_location("e235_field",FIELD/"run.py")
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def release_source(path):
    release=read(path)
    assert release["old_gate_passed"] is True and release["new_gate_passed"] is True
    source=Path(release["source"]).resolve(); manifest=Path(release["manifest"]).resolve()
    assert source.is_dir() and source.is_relative_to(STUDY) and manifest.is_relative_to(STUDY)
    assert digest(manifest)==release["manifest_sha256"]
    for n,h in read(manifest).items():
        item=(source/n).resolve()
        assert item.is_relative_to(source) and digest(item)==h
    return source,manifest,release["manifest_sha256"]

async def execute(args):
    plan,waves,materials=registered()
    source,manifest,seal=release_source(args.release)
    wave=next(w for w in waves if w["name"]==args.wave)
    base=HERE/"runs"/args.wave
    base.mkdir(parents=True,exist_ok=True)
    previous=sorted(base.glob("attempt-*"))
    for folder in previous:
        if (folder/"complete.json").exists() or any(folder.glob("*/launch.json")):
            raise ValueError("A prior attempt already entered the submission phase; preserve its full denominator")
    target=base/f"attempt-{len(previous)+1:02d}"
    target.mkdir(exist_ok=False)
    create(target/"start.json",dict(plan_sha256=digest(HERE/"plan.json"),manifest_sha256=seal,
        release_sha256=digest(args.release),source=str(source),cases=wave["cases"],at=time.time()))
    driver=load_runner()
    from msvcrt import locking,LK_NBRLCK,LK_UNLCK
    lockfile=HISTORY/"deployment/21641-campaign.lock"
    with lockfile.open("rb") as lease:
        locking(lease.fileno(),LK_NBRLCK,1)
        try:
            stamp=time.monotonic()
            while True:
                sample=await driver.snapshot(target/"probe-retries.jsonl")
                assert sample["same_pacer_config"],"Adaptive Pacer configuration differs"
                assert any(m["id"]==plan["engine"] and Path(m["root"]).name==plan["model_root_basename"] for m in sample["model"]),"Live model differs"
                if sample["idle"]: break
                if time.monotonic()-stamp>=args.wait_seconds: raise TimeoutError("GPU/Pacer still in use")
                await asyncio.sleep(5)
            create(target/"before.json",sample)
            create(target/"identity.json",driver.fold_identity(sample))
            original=driver.deploy
            def deploy(label,work,p,sha):
                create(work/"registered.json",wave)
                return original(label,work,p,sha)
            driver.deploy=deploy
            driver.FIELD=HERE
            p=dict(candidate_dir=str(source),released_manifest=str(manifest))
            p[f'cases{wave["load"]}']=wave["cases"]
            await driver.wave(p,"candidate",wave["load"],1,target,seal,materials[wave["kind"]])
            create(target/"complete.json",dict(name=wave["name"],submitted=wave["load"],finished=time.time()))
        except Exception as error:
            create(target/"failure.json",dict(type=type(error).__name__,message=str(error)[:400],at=time.time()))
            raise
        finally:
            lease.seek(0);locking(lease.fileno(),LK_UNLCK,1)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="action")
    live=sub.add_parser("run")
    live.add_argument("--wave",required=True,choices=[w["name"] for w in read(HERE/"plan.json")["waves"]])
    live.add_argument("--release",required=True,type=Path)
    live.add_argument("--wait-seconds",type=int,default=120)
    args=parser.parse_args()
    if args.action=="run": asyncio.run(execute(args))
    else:
        plan,waves,_=registered()
        print("Offline verified:",len(waves),"waves,",sum(w["load"] for w in waves),"planned submissions")

