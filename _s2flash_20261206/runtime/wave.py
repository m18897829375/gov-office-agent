"""Run an isolated native DSH Flash pilot or sealed old-topic wave."""
import argparse
import asyncio
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time
import types

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIELD = ROOT / "_s2advance_20261206/field"
DELIVERY = FIELD.parent / "delivery"
HISTORY = ROOT / "_s2repair_20261205/field"
sys.path[:0] = [str(HISTORY), str(HISTORY / "post-entry"), str(FIELD.parent / "review")]
from design import digest, save
import httpx
import psutil
from playwright.async_api import async_playwright
import runner
from operation_check import audit

spec = importlib.util.spec_from_file_location("registered_e235", FIELD / "run.py")
historic = importlib.util.module_from_spec(spec)
spec.loader.exec_module(historic)
read = historic.read

BASE_ENV = {"PATH","PATHEXT","SYSTEMROOT","WINDIR","TEMP","TMP","USERPROFILE","APPDATA","LOCALAPPDATA",
            "PROGRAMDATA","COMSPEC","SYSTEMDRIVE","HOMEDRIVE","HOMEPATH"}
MODEL = "deepseek-flash"

def env_base():
    return {k:v for k,v in os.environ.items() if k.upper() in BASE_ENV}

def change(path, old, new, count=1):
    raw = path.read_bytes()
    assert raw.count(old.encode()) == count, (path,old,count)
    path.write_bytes(raw.replace(old.encode(), new.encode()))

def deploy(work, relay_port, relay_token, source, manifest_path, expected_sha, route_health=False):
    seal = read(DELIVERY/"seal.json")
    assert digest(DELIVERY/"sha256.json") == seal["manifest_sha256"]
    assert digest(manifest_path)==expected_sha
    manifest = read(manifest_path)
    assert source.resolve().is_relative_to(ROOT) and len(manifest)>=680
    for key, checksum in manifest.items():
        src = source/key
        assert src.resolve().is_relative_to(source.resolve())
        dest = work/"work"/key
        assert dest.resolve().is_relative_to((work/"work").resolve()) and digest(src) == checksum
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src,dest)
        assert digest(dest)==checksum
    repo = work/"work/harness-v1"
    profile = repo/"dsh/profile/cordis.patch.yml"
    raw = profile.read_text("utf8")
    a = raw.index("# ---- 1.")
    b = raw.index("- id: llm-deepseek\n", a)
    block = raw[a:b].replace("moe-a3b", MODEL).replace("MoE A3B (vLLM 6017)", "DeepSeek Flash")
    block = block.replace("本机 vLLM 6017", "DeepSeek 官方 API").replace("MOE_A3B_API_KEY","FLASH_RELAY_TOKEN")
    block = block.replace("http://127.0.0.1:6017/v1",f"http://127.0.0.1:{relay_port}/v1")
    profile.write_text(raw[:a]+block+raw[b:],encoding="utf8")
    for key in ("scenarios/dsh_generator.py","scripts/web_server.py"):
        change(repo/key, '"dsh/moe-a3b"', '"dsh/deepseek-flash"')
    if route_health:
        from flash_route_health import patch
        patch(repo)
    change(repo/"dsh/run_task.py", 'env[DEFAULT_API_KEY_ENV] = DEFAULT_API_KEY_VALUE', 'env.pop(DEFAULT_API_KEY_ENV, None)')
    route = read(HISTORY/"day-20261206-39924/live/common-route.json")
    assert all(digest(Path(route[x])) == route[x+"_sha256"] for x in ("exe","cli_container"))
    with socket.socket() as s:
        s.bind(("127.0.0.1",0))
        port = s.getsockname()[1]
    home = work/"home"
    runtime = work/"runtime"
    env = env_base()
    env.update(GOV_DSH_EXE=route["exe"],GOV_DSH_CLI=route["cli"],GOV_DSH_REPO=str(repo),
               GOV_DSH_HOME=str(home),GOV_DSH_PROFILE_NAME="biz",GOV_SCENARIO_RUN_ROOT=str(runtime),
               GOV_DSH_API_BASE=f"http://127.0.0.1:{port}",FLASH_RELAY_TOKEN=relay_token,FLASH_RELAY_PORT=str(relay_port),
               PYTHONUTF8="1",PYTHONDONTWRITEBYTECODE="1")
    assert "DEEPSEEK_API_KEY" not in env
    with (work/"setup.log").open("xb") as log:
        subprocess.run([sys.executable,str(repo/"dsh/setup_home.py"),"--home",str(home)],cwd=repo,
                       env=env,stdout=log,stderr=log,check=True)
    assert (home/"profiles/biz/cordis.patch.yml").read_bytes()==profile.read_bytes()
    cmd = [sys.executable,"-B","-u",str(repo/"scripts/web_server.py"),"--host","127.0.0.1",
           "--port",str(port),"--engine","dsh","--dsh-home",str(home)]
    save(work/"prepared.json",dict(version="flash",route_health=route_health,repo=str(repo),runtime=str(runtime),home=str(home),
         base_seal=seal["manifest_sha256"],active_profile=digest(profile),cmd=cmd,relay_port=relay_port,
         exe_sha256=route["exe_sha256"],cli_container_sha256=route["cli_container_sha256"],
         source=str(source),source_manifest=str(manifest_path),source_sha256=expected_sha,
         active_files={str(f.relative_to(repo)):digest(f) for f in [profile,repo/"scripts/web_server.py",repo/"dsh/run_task.py",repo/"scenarios/dsh_generator.py"]}))
    with (work/"server.log").open("xb") as log:
        proc=subprocess.Popen(cmd,cwd=repo,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    return proc,psutil.Process(proc.pid),port

async def wave(args, secret):
    assert re.fullmatch(r"[a-zA-Z0-9_-]{1,48}",args.name)
    work=HERE/"runs"/args.name
    work.mkdir(exist_ok=False,parents=True)
    plan=historic.plan()
    ids=plan["cases5" if args.load==1 else "cases"+str(args.load)][:args.load]
    _,materials=runner.frozen()
    if args.materials:
        material_file=args.materials.resolve()
        assert material_file.is_relative_to(HERE.parent.resolve())
        entries=read(material_file)[args.offset:args.offset+args.load]
        assert args.offset>=0 and len(entries)==args.load
        ids=[e["id"] for e in entries]
        assert len(set(ids))==len(ids) and all(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}",x) for x in ids)
        materials={e["id"]:e for e in entries}
    save(work/"registered.json",dict(cases=ids,source=digest(args.materials or HISTORY/"materials-v2.json"),
          e235_plan=digest(FIELD/"plan.json"),load=args.load,offset=args.offset,local_only=args.prepare))
    proc=owner=relay=None
    try:
        if args.prepare and not args.flash_route_health:
            port,token=1,"offline-disabled"
        else:
            assert args.prepare or secret,"Missing DEEPSEEK_API_KEY in runner process environment"
            renv=env_base()
            renv["DEEPSEEK_API_KEY"]="" if args.prepare else secret
            relay=subprocess.Popen([sys.executable,"-B",str(HERE/"relay.py"),str(work)],env=renv,
                  stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            handshake=json.loads(relay.stdout.readline())
            port,token=handshake["port"],handshake["token"]
        proc,owner,http_port=deploy(work,port,token,args.source.resolve(),args.manifest.resolve(),args.sha256,args.flash_route_health)
        base=f"http://127.0.0.1:{http_port}/"
        async with httpx.AsyncClient(trust_env=False,timeout=3) as client:
            for i in range(80):
                assert proc.poll() is None, "workbench stopped"
                try:
                    response=await client.get(base+"v1/scenarios/meta",headers={"Authorization":"Bearer clerk-key"})
                    meta=response.raise_for_status().json()["engine"]
                    if meta["ready"] and not meta["mock"] and meta["kind"]=="dsh" and meta["model"]=="dsh/deepseek-flash" and Path(meta["dsh_home"])==work/"home":
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(.5)
            else:
                raise RuntimeError("Workbench readiness timeout")
        if args.flash_route_health:
            async with httpx.AsyncClient(trust_env=False,timeout=3) as client:
                health=(await client.get(base+"v1/healthz")).raise_for_status().json()
                registry=(await client.get(base+"v1/models",headers={"Authorization":"Bearer clerk-key"})).raise_for_status().json()
            assert health["model"]==health["router"]["active"]==registry["active"]==MODEL
            assert [r["id"] for r in registry["models"]]==[MODEL] and meta["backend"]=="DeepSeek API"
            assert meta["startup_probe"]=="local relay route only"
            save(work/"public-model-identity.json",dict(health=health,registry=registry,scenario=meta))
        save(work/"engine.json",meta)
        obs=runner.OBS.replace(" const seen=new Set();",(FIELD/"viewport.js").read_text("utf-8-sig")+"\n const seen=new Set();")
        obs=obs.replace("    once('body',d);","""    once('body',d);
    if(!seen.has('visible_body')){
      const viewport=inspectParagraph(visible(e)?e:p,body);
      once('initial_body_viewport',{task_id:t.id,rev,viewport});
      if(viewport.visible)once('visible_body',{task_id:t.id,rev,viewport});
    }""")
        assert "initial_body_viewport" in obs
        counter=[]
        def admit():
            assert not args.prepare and len(counter)<len(ids)
            counter.append(time.time())
        prepare=types.FunctionType(runner.prepare.__code__,dict(vars(runner),OBS=obs,check_admission=admit),argdefs=runner.prepare.__defaults__)
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel="msedge",args=["--disable-background-timer-throttling","--disable-renderer-backgrounding","--disable-backgrounding-occluded-windows"])
            ops=await asyncio.gather(*(prepare(browser,base,materials[c],work/"cases"/c,True) for c in ids))
            if args.prepare:
                await browser.close()
                print("Prepared native workbench and matched forms",len(ids),flush=True)
                return
            start=time.time()
            save(work/"launch.json",dict(start=start,cases=ids))
            await asyncio.gather(*(op() for op in ops))
            end=time.time()
            await browser.close()
        save(work/"end.json",dict(start=start,end=end,admitted=len(counter)))
        save(work/"operation-audit.json",[audit(work/"cases"/c,work/"runtime") for c in ids])
        save(work/"cases/binding.json",dict(prepared=str(work)))
        verify = [str(HERE/"verify_new.py"),str(work),str(args.materials)] if args.materials else [str(FIELD/"verify.py"),str(work)]
        subprocess.run([sys.executable,"-B",*verify],check=True)
        subprocess.run([sys.executable,"-B",str(HERE/"reconcile.py"),str(work)],check=True)
        print("Native wave complete",work,flush=True)
    finally:
        if proc: historic.stop(proc,owner)
        if relay:
            relay.stdin.close()
            try: relay.wait(15)
            except subprocess.TimeoutExpired:
                relay.kill()
                relay.wait()

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--name",required=True)
    parser.add_argument("--load",type=int,choices=[1,5,20],required=True)
    parser.add_argument("--prepare",action="store_true")
    parser.add_argument("--flash-route-health",action="store_true")
    parser.add_argument("--materials",type=Path)
    parser.add_argument("--offset",type=int,default=0)
    parser.add_argument("--source",type=Path,default=DELIVERY/"candidate")
    parser.add_argument("--manifest",type=Path,default=DELIVERY/"sha256.json")
    parser.add_argument("--sha256",default="bfb2e777894741b85b3195ded00f44cc65cae9e0b226dec7e956faab9347242b")
    args=parser.parse_args()
    api_key=os.environ.pop("DEEPSEEK_API_KEY",None)
    asyncio.run(wave(args,api_key))
