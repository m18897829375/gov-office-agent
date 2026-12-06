"""Single local campaign owner; reuse the same isolated workbench per cell."""
import asyncio
import json
import msvcrt
import os
import subprocess
import sys
import time
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
import httpx
import psutil
from cutoff import check_admission,StopAdmission,CLOSE,ADMIT_UNTIL,HARD_STOP
from runner import HERE,read,save,execute,groups,frozen
from design import digest

DEP=Path(os.environ.get('S2_FIELD_DEPLOYMENT',HERE/'deployment'))
def stamp(): return datetime.now(timezone.utc).isoformat()
def proc_identity(pid):
    p=psutil.Process(pid)
    return {'pid':pid,'process_created_s':p.create_time()}
def holds(identity):
    try: return psutil.Process(identity['pid']).create_time()==identity['process_created_s']
    except psutil.NoSuchProcess: return False

def find_existing(port):
    paths=[p for p in Path(os.environ.get('S2_FIELD_LIVE_ROOT',HERE.parent/'live')).glob('*/prepared.json') if '--port' in read(p)['argv'] and
           read(p)['argv'][read(p)['argv'].index('--port')+1]==str(port)]
    if len(paths)>1: raise RuntimeError('multiple isolated workbenches claim the same port')
    return paths[0].parent if paths else None

def workbench(cell,version,port):
    repo=HERE.parent/'A/harness-v1'
    sys.path.insert(0,str(repo));sys.dont_write_bytecode=True
    from dsh import run_task as runtime
    work=find_existing(port)
    if work is None:
        log=(DEP/(cell+'-'+str(port)+'.log')).open('xb')
        cmd=[sys.executable,'-B',str(HERE.parent/'live_workbench.py'),version,'--pacer','http://127.0.0.1:6020/v1',
             '--port',str(port),'--exe',str(runtime.DEFAULT_EXE),'--cli',str(runtime.DEFAULT_CLI),'--serve']
        p=subprocess.Popen(cmd,cwd=HERE,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
        save(DEP/(cell+'-'+str(port)+'-launcher.json'),proc_identity(p.pid))
    elif os.environ.get('S2_FIELD_DAY_END'):
        # Resume the exact same cell with its original DB, profile, and business evidence.
        from runner import verify_route
        prep=read(work/'prepared.json')
        verify_route(prep)
        try:
            with httpx.Client(trust_env=False,timeout=2) as client:
                existing=client.get(f'http://127.0.0.1:{port}/v1/scenarios/meta',headers={'Authorization':'Bearer clerk-key'})
                existing.raise_for_status()
        except httpx.ConnectError:
            env={k:v for k,v in os.environ.items() if k.upper() in {'PATH','PATHEXT','SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','COMSPEC','SYSTEMDRIVE','HOMEDRIVE','HOMEPATH','MOE_A3B_API_KEY'}}
            route=prep['route']
            env.update(GOV_DSH_EXE=route['exe'],GOV_DSH_CLI=route['cli'],GOV_DSH_REPO=prep['repo'],GOV_DSH_HOME=prep['home'],GOV_DSH_PROFILE_NAME='biz',GOV_SCENARIO_RUN_ROOT=prep['runtime'],GOV_DSH_API_BASE=f'http://127.0.0.1:{port}',PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
            label=f"{cell}-{time.time_ns()}"
            log=(DEP/(label+'.log')).open('xb')
            p=subprocess.Popen(prep['argv'],cwd=prep['repo'],env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
            save(DEP/(label+'-launcher.json'),dict(**proc_identity(p.pid),verified_argv=prep['argv'],verified_cwd=prep['repo']))
    for _ in range(50):
        work=find_existing(port)
        if work:
            prep=read(work/'prepared.json')
            if prep['version']!=version:raise ValueError('wrong version on cell port')
            try:
                with httpx.Client(trust_env=False,timeout=2) as c:
                    status=c.get(f'http://127.0.0.1:{port}/v1/scenarios/meta',headers={'Authorization':'Bearer clerk-key'}).raise_for_status().json()['engine']
                if status.get('ready') and status.get('mock') is False and Path(status['dsh_home'])==Path(prep['home']):return work
            except httpx.HTTPError: pass
        time.sleep(.5)
    raise RuntimeError(f'isolated workbench unavailable for {cell}; evidence retained')

async def main():
    check_admission()
    DEP.mkdir(exist_ok=True)
    # Actual kernel lock released on process exit; stale PID metadata cannot imply ownership.
    lock=(DEP/'21641-campaign.lock').open('a+b')
    lock.seek(0)
    msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    folder=DEP/('attempt-'+str(time.time_ns()))
    folder.mkdir()
    save(folder/'owner.json',dict(**proc_identity(os.getpid()),start=stamp(),source='user_current_chat'))
    samples=HERE.parent/'field-infra/samples.jsonl'
    while True:
        check_admission()
        recent=json.loads(samples.read_text('utf8').splitlines()[-1])
        age=(datetime.now(timezone.utc)-datetime.fromisoformat(recent['utc'])).total_seconds()
        if 0<=age<12 and recent.get('idle_s',0)>120:break
        await asyncio.sleep(2)
    age=(datetime.now(timezone.utc)-datetime.fromisoformat(recent['utc'])).total_seconds()
    if not (0<=age<12 and recent.get('ok') is True and recent.get('idle_s',0)>120
            and recent.get('gpu_processes')==['9857, VLLM::EngineCore']
            and all(recent.get(k)==0 for k in ('in_flight','queue_depth','num_requests_running','num_requests_waiting','gpu_util'))):
        raise RuntimeError('fresh independently verified idle window required')
    with httpx.Client(trust_env=False,timeout=3) as client:
        pc=client.get('http://127.0.0.1:6020/queue/status').raise_for_status().json()
        ids=[v['id'] for v in client.get('http://127.0.0.1:6017/v1/models').raise_for_status().json()['data']]
    if ids!=['moe-a3b'] or pc['queue_depth'] or pc['in_flight'] or pc['engine_running'] or pc['engine_waiting']:
        raise RuntimeError('GPU or Pacer changed during recheck')
    save(folder/'start-window.json',dict(verified=recent,recheck=stamp(),pacer_config=pc['config'],model=ids))
    blocks,_=frozen()
    cells=list(dict.fromkeys(f"{w['group']}-{w['version']}-{w['load']}" for w in blocks))
    save(folder/'timing.json',dict(close=CLOSE.isoformat(),admission_until=ADMIT_UNTIL.isoformat(),hard_stop=HARD_STOP.isoformat(),order='frozen AA then crossover by round and load, diagnostics/specials last'))
    os.environ['S2_FIELD_RELEASE']='offline-reviewed-dsh-ready-idle-verified'
    for key,ws in groups(blocks).items():
        check_admission()
        w=ws[0]
        cell=f"{w['group']}-{w['version']}-{w['load']}"
        if all((HERE/'live-results'/cell/wave['id']/'end.json').is_file() for wave in ws):
            continue
        work=workbench(cell,w['version'],3410+cells.index(cell))
        evidence=folder/(key+'.json')
        save(evidence,dict(block=key,created=stamp(),work=str(work)))
        print(stamp(),key,'starting',flush=True)
        await execute(SimpleNamespace(block=key,prepared=work,browser='msedge'))
        print(stamp(),key,'completed',flush=True)
    save(folder/'complete.json',dict(at=stamp()))
if __name__=='__main__': asyncio.run(main())

