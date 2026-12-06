"""Run only the four registered waves on isolated, verified source copies."""
import argparse
import asyncio
import json
import msvcrt
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import types

sys.dont_write_bytecode=True
FIELD=Path(__file__).resolve().parent
ROOT=FIELD.parents[1]
HISTORY=ROOT/'_s2repair_20261205/field'
sys.path[:0]=[str(HISTORY),str(HISTORY/'post-entry'),str(FIELD.parent/'review')]
import httpx
import psutil
from playwright.async_api import async_playwright
import runner
from design import digest,save
from field_identity import sample
from operation_check import audit

def read(p):
    return json.loads(p.read_text('utf-8-sig'))

def plan():
    p=read(FIELD/'plan.json')
    assert p['order']==[['baseline',5],['candidate',5],['candidate',20],['baseline',20]]
    assert sum(load for label,load in p['order'])==p['max_submitted']==50
    for n in [5,20]:
        assert len(set(p[f'cases{n}']))==len(p[f'cases{n}'])==n
    assert digest(HISTORY/'materials-v2.json')==p['materials_sha256']
    return p

def deploy(label,work,p,seal):
    cand=ROOT/p['base_dir' if label=='baseline' else 'candidate_dir']
    manifest=(HISTORY.parent/'entryfix-20261206/qa/D-debug4/sha256.json' if label=='baseline' else Path(p['released_manifest']))
    assert digest(manifest)==seal
    repo=work/'work/harness-v1'
    for name,h in read(manifest).items():
        src=(cand/name).resolve()
        dest=(work/'work'/name).resolve()
        assert src.is_relative_to(cand.resolve()) and dest.is_relative_to((work/'work').resolve()) and digest(src)==h
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(src,dest)
        assert digest(dest)==h
    route=read(HISTORY/'day-20261206-39924/live/common-route.json')
    assert route['pacer']=='http://127.0.0.1:6020/v1'
    assert all(digest(Path(route[n]))==route[n+'_sha256'] for n in ['exe','cli_container'])
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0))
        port=sock.getsockname()[1]
    home=work/'home'
    rt=work/'runtime'
    keep={'PATH','PATHEXT','SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','COMSPEC','SYSTEMDRIVE','HOMEDRIVE','HOMEPATH','MOE_A3B_API_KEY'}
    env={k:v for k,v in os.environ.items() if k.upper() in keep}
    env.update(GOV_DSH_EXE=route['exe'], GOV_DSH_CLI=route['cli'], GOV_DSH_REPO=str(repo),
        GOV_DSH_HOME=str(home),GOV_DSH_PROFILE_NAME='biz',GOV_SCENARIO_RUN_ROOT=str(rt),
        GOV_DSH_API_BASE=f'http://127.0.0.1:{port}',PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
    template=repo/'dsh/profile/cordis.patch.yml'
    raw=template.read_bytes()
    assert raw.count(b'http://127.0.0.1:6017/v1')==1
    active=raw.replace(b'http://127.0.0.1:6017/v1',route['pacer'].encode(),1)
    template.write_bytes(active)
    with (work/'setup.log').open('xb') as log:
        subprocess.run([sys.executable,str(repo/'dsh/setup_home.py'),'--home',str(home)],cwd=repo,env=env,stdout=log,stderr=log,check=True)
    assert (home/'profiles/biz/cordis.patch.yml').read_bytes()==active
    cmd=[sys.executable,'-u',str(repo/'scripts/web_server.py'),'--host','127.0.0.1','--port',str(port),'--engine','dsh','--dsh-home',str(home)]
    save(work/'prepared.json',dict(label=label,version=label,source=str(cand),manifest=str(manifest),seal=seal,active_profile=digest(template),
        repo=str(repo),runtime=str(rt),home=str(home),pacer=route['pacer'],port=port,cmd=cmd))
    with (work/'server.log').open('xb') as log:
        proc=subprocess.Popen(cmd,cwd=repo,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    owner=psutil.Process(proc.pid)
    save(work/'owner.json',dict(pid=proc.pid,created=owner.create_time()))
    return proc,owner,port

def stop(proc,owner):
    if proc.poll() is not None:return
    assert psutil.Process(proc.pid).create_time()==owner.create_time()
    children=owner.children(recursive=True)
    for child in children:
        try:child.terminate()
        except psutil.NoSuchProcess:pass
    owner.terminate()
    _,remaining=psutil.wait_procs(children+[owner],timeout=5)
    for child in remaining:
        try:child.kill()
        except psutil.NoSuchProcess:pass

def fold_identity(s):
    return [s[k] for k in ['ssh_port','tunnel_pid','tunnel_started','pacer_pid','pacer_started','model','vllm']]+[s['gpu'][0].rsplit(',',1)[0],s['gpu'][1:]]

async def snapshot(log):
    for attempt in range(1,6):
        try:
            return await asyncio.to_thread(sample)
        except (OSError,subprocess.SubprocessError,httpx.HTTPError) as error:
            with log.open('a',encoding='utf8') as f:
                f.write(json.dumps(dict(time=time.time(),attempt=attempt,error=type(error).__name__,code=getattr(error,'returncode',None)))+'\n')
            if attempt==5:raise
            await asyncio.sleep(2)

async def wave(p,label,n,index,target,seal,materials):
    work=target/f'{index}-{label}-{n}'
    work.mkdir()
    proc,owner,port=deploy(label,work,p,seal)
    base=f'http://127.0.0.1:{port}/'
    try:
        async with httpx.AsyncClient(trust_env=False,timeout=3) as client:
            for _ in range(80):
                assert proc.poll() is None
                try:
                    resp=await client.get(base+'v1/scenarios/meta',headers={'Authorization':'Bearer clerk-key'})
                    meta=resp.raise_for_status().json()['engine']
                    if meta['ready'] and meta['kind']=='dsh' and meta['mock'] is False and Path(meta['dsh_home'])==work/'home':break
                except httpx.HTTPError:pass
                await asyncio.sleep(.5)
            else:raise RuntimeError('Isolated workbench failed to become ready')
        # The historical browser observer is reused verbatim, with its old calendar
        # deadline replaced by this experiment's sealed plan and per-wave limit.
        ids=p[f'cases{n}']
        counter=[]
        def admit():
            assert len(counter)<n and digest(FIELD/'plan.json')==read(target/'start.json')['plan_sha256']
            counter.append(time.time())
        obs=runner.OBS.replace(" const seen=new Set();",(FIELD/'viewport.js').read_text('utf-8-sig')+"\n const seen=new Set();")
        obs=obs.replace("    once('body',d);","""    once('body',d);
    if(!seen.has('visible_body')){
      const viewport=inspectParagraph(visible(e)?e:p,body);
      once('initial_body_viewport',{task_id:t.id,rev,viewport});
      if(viewport.visible)once('visible_body',{task_id:t.id,rev,viewport});
    }""")
        assert 'initial_body_viewport' in obs
        prepare=types.FunctionType(runner.prepare.__code__,dict(vars(runner),OBS=obs,check_admission=admit),argdefs=runner.prepare.__defaults__)
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel='msedge',args=['--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows'])
            ops=await asyncio.gather(*(prepare(browser,base,materials[c],work/'cases'/c,True) for c in ids))
            while True:
                pre=await snapshot(work/'probe-retries.jsonl')
                assert fold_identity(pre)==read(target/'identity.json') and pre['same_pacer_config']
                if pre['idle']:break
                await asyncio.sleep(5)
            save(work/'preflight.json',pre)
            start=time.time()
            save(work/'launch.json',dict(start=start,cases=ids))
            await asyncio.gather(*(op() for op in ops))
            end=time.time()
            await browser.close()
        save(work/'end.json',dict(start=start,end=end,admitted=len(counter)))
        jobs=runner.pacer_event_window(start,end)
        save(work/'pacer-jobs.json',jobs)
        post=await snapshot(work/'probe-retries.jsonl')
        save(work/'postflight.json',post)
        assert fold_identity(pre)==fold_identity(post)
        assert jobs and any(j['release_ts'] and j['path'].endswith('/chat/completions') for j in jobs)
        save(work/'operation-audit.json',[audit(work/'cases'/c,work/'runtime') for c in ids])
        save(work/'cases/binding.json',dict(prepared=str(work)))
        subprocess.run([sys.executable,'-B',str(FIELD/'verify.py'),str(work)],check=True)
        print('completed',label,n,len(jobs),flush=True)
    finally:
        stop(proc,owner)

async def run(seal,manifest,source):
    p=plan()
    # Coordinate with legacy field drivers using their existing byte-range lock.
    # No content is written to the legacy file; Windows releases the handle on exit.
    lockfile=HISTORY/'deployment/21641-campaign.lock'
    lease=lockfile.open('rb')
    msvcrt.locking(lease.fileno(),msvcrt.LK_NBRLCK,1)
    assert source.resolve().is_relative_to((FIELD.parent/'grounding').resolve()) and manifest.resolve().is_relative_to((FIELD.parent/'grounding').resolve())
    gate=read(FIELD/'release.json')
    assert gate['sha256']==digest(FIELD/'plan.json') and gate['manifest_sha256']==seal and gate['author']=='lead'
    assert (ROOT/gate['manifest']).resolve()==manifest.resolve() and (ROOT/gate['source']).resolve()==source.resolve()
    p['candidate_dir']=str(source.resolve())
    p['released_manifest']=str(manifest.resolve())
    assert digest(manifest)==seal
    baseline='146233e87dc810cc76a139219c661658a21e812e3a74076da0b530318248dd57'
    target=FIELD/'live'
    target.mkdir(exist_ok=False)
    save(target/'start.json',dict(at=time.time(),plan_sha256=digest(FIELD/'plan.json'),baseline=baseline,candidate=seal,manifest=str(manifest.resolve()),source=str(source.resolve())))
    s=await snapshot(target/'probe-retries.jsonl')
    assert s['same_pacer_config'] and s['ssh_port']=='39924'
    save(target/'identity.json',fold_identity(s))
    save(target/'lease.json',dict(file=str(lockfile),pid=os.getpid(),acquired=time.time()))
    _,materials=runner.frozen()
    for i,(label,n) in enumerate(p['order'],1):
        await wave(p,label,n,i,target,baseline if label=='baseline' else seal,materials)
    save(target/'complete.json',dict(at=time.time(),submissions=50))
    lease.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--released-candidate-sha256')
    parser.add_argument('--manifest',type=Path)
    parser.add_argument('--source',type=Path)
    args=parser.parse_args()
    if args.released_candidate_sha256:
        asyncio.run(run(args.released_candidate_sha256,args.manifest,args.source))
    else:
        print('registered waves',plan()['order'])
