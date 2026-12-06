"""Resume frozen S2 experiment in the independently identified December 6 host stratum."""
import argparse
import asyncio
import json
import msvcrt
import os
import re
import sys
import time
from collections import Counter
from contextlib import closing
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
import httpx
import psutil

HERE=Path(__file__).resolve().parent
DAY=HERE/'day-20261206-39924'
LIVE=DAY/'live'
DEP=DAY/'deployment'
RESULT=DAY/'live-results'
INFRA=HERE.parent/'field-infra/20261206'
os.environ.update(S2_FIELD_LIVE_ROOT=str(LIVE),S2_FIELD_DEPLOYMENT=str(DEP),S2_FIELD_DAY_END='2026-12-06T22:00:00+08:00')
from cutoff import check_admission,CLOSE,ADMIT_UNTIL,HARD_STOP
from runner import frozen,groups,read,save,execute
from drive_live import workbench,holds,proc_identity,stamp
from design import digest
from preflight import check
from night_guard import release

def create_plan():
    check()
    blocks,materials=frozen()
    closure=read(HERE/'daily/20261205-215257/continuation.json')
    prior=HERE/'live-results'
    finished={w['id'] for w in blocks if (prior/f"{w['group']}-{w['version']}-{w['load']}"/w['id']/'end.json').is_file()}
    n=sum(len(w['cases']) for w in blocks if w['id'] in finished)
    if finished!=set(closure['completed_wave_ids']) or n!=300:raise ValueError('Past completion mismatch')
    remaining=[dict(w,source_wave=w['id'],purpose='original') for w in blocks if w['id'] not in finished]
    if [w['id'] for w in remaining]!=closure['remaining_wave_ids'] or remaining[0]['id']!='main-D-20-1-0':
        raise ValueError('Continuation order mismatch')
    byid={w['id']:w for w in blocks}
    extra=[]
    for r in (0,1):
        src=byid['aa-A-5-0-0']
        extra.append(dict(src,id=f'calibration-A-5-{r}-0',group='calibration',round=r,source_wave=src['id'],purpose='morning AA'))
    for v in 'BCA':
        src=byid[f'main-{v}-20-1-0']
        extra.append(dict(src,id=f'bridge-{v}-20-1-0',group='bridge',source_wave=src['id'],purpose='within-host matched round 2'))
    plan=dict(host='39924',date='2026-12-06',timezone='Asia/Shanghai',model='moe-a3b',prior_host='21641',previous_submissions=300,
              frozen_manifest=digest(HERE/'manifest-v2.json'),frozen_materials=digest(HERE/'materials-v2.json'),previous_continuation=digest(HERE/'daily/20261205-215257/continuation.json'),
              close=CLOSE.isoformat(),admission_until=ADMIT_UNTIL.isoformat(),hard_stop=HARD_STOP.isoformat(),blocks=extra+remaining)
    assert sum(len(w['cases']) for w in extra)==70 and sum(len(w['cases']) for w in remaining)==780
    DAY.mkdir(exist_ok=True)
    for p in (DEP,LIVE,RESULT):p.mkdir(exist_ok=True)
    if (DAY/'plan.json').exists():
        if read(DAY/'plan.json')!=plan:raise ValueError('Today plan differs from frozen plan')
    else:save(DAY/'plan.json',plan)
    return plan

def local_identity():
    listeners={c.laddr.port:c.pid for c in psutil.net_connections('tcp') if c.status=='LISTEN' and c.laddr.port in (6017,6020)}
    if set(listeners)!={6017,6020}:raise RuntimeError('local tunnel or Pacer missing')
    t=psutil.Process(listeners[6017]);p=psutil.Process(listeners[6020])
    argv=t.cmdline()
    ssh_port=argv[argv.index('-p')+1] if '-p' in argv else None
    if ssh_port!='39924' or '6017:127.0.0.1:6017' not in argv or t.name().lower()!='ssh.exe':
        raise ValueError('Actual SSH forwarding differs from 39924')
    if p.name().lower()!='python.exe' or 'pacer' not in p.cmdline():raise ValueError('Unexpected 6020 process')
    return dict(instance=ssh_port,tunnel=proc_identity(t.pid),pacer=proc_identity(p.pid),engine='http://127.0.0.1:6017',route='http://127.0.0.1:6020/v1')

def latest(infra=INFRA):
    line=(infra/'samples.jsonl').read_text('utf8').splitlines()[-1]
    row=json.loads(line)
    age=(datetime.now(timezone.utc)-datetime.fromisoformat(row['utc'])).total_seconds()
    return row,age

class Today:
    def __init__(self,identity,engine_process,infra=INFRA):
        self.infra=infra
        self.identity=dict(identity,engine_process=engine_process,date='2026-12-06')
        self.base=identity
        self.engine_process=engine_process
    def check_local_route(self):
        if local_identity()!=self.base:raise RuntimeError('Route identity changed. Inspect before continuing.')
    def check_before_wave(self,w,overlap):
        self.check_local_route()
        since=None
        with httpx.Client(trust_env=False,timeout=5) as c:
            while True:
                check_admission()
                row,age=latest(self.infra)
                if row.get('gpu_processes')!=[self.engine_process] or not row.get('ok') or not 0<=age<15:
                    if since is None:since=stamp()
                    time.sleep(2);continue
                q=c.get('http://127.0.0.1:6020/queue/status').raise_for_status().json()
                conf=q.get('config',{})
                if q.get('max_in_flight')!=16 or conf.get('cold_max_in_flight')!=12 or conf.get('pace_ms')!=100 or conf.get('engine_base')!='http://127.0.0.1:6017':
                    raise RuntimeError('Pacer changed configuration')
                if not overlap:
                    metrics=c.get('http://127.0.0.1:6017/metrics').raise_for_status().text
                    def vals(key):
                        result=[float(v) for v in re.findall(r'^vllm:'+key+r'\{[^}]+\} (\S+)',metrics,re.M)]
                        if not result: raise RuntimeError('Missing engine counter')
                        return sum(result)
                    idle=not any([vals('num_requests_running'),vals('num_requests_waiting'),q['queue_depth'],q['in_flight']])
                    if not idle:
                        if since is None:since=stamp()
                        time.sleep(2);continue
                    if since and row.get('idle_s',0)<=120:
                        time.sleep(2);continue
                return

def reconcile_unsubmitted(plan,attempt):
    for w in plan['blocks']:
        cell=f"{w['group']}-{w['version']}-{w['load']}"
        wave=RESULT/cell/w['id']
        if not wave.exists() or (wave/'end.json').is_file(): continue
        if not wave.resolve().is_relative_to(RESULT.resolve()): raise ValueError('Unexpected wave path')
        if (wave/'launch.json').exists() or any(wave.rglob('timeline.jsonl')):
            raise RuntimeError('Preserved interrupted submission; reconcile raw evidence first: '+w['id'])
        saved=attempt/'never-submitted'/cell/w['id']
        saved.parent.mkdir(parents=True,exist_ok=True)
        if saved.exists():raise ValueError('Restart archive path collision')
        wave.rename(saved)

async def run():
    check_admission()
    plan=create_plan()
    lock=(HERE/'deployment/21641-campaign.lock').open('a+b')
    lock.seek(0);msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    attempt=DEP/('attempt-'+str(time.time_ns()));attempt.mkdir()
    reconcile_unsubmitted(plan,attempt)
    identity=local_identity()
    save(attempt/'owner.json',dict(**proc_identity(os.getpid()),at=stamp(),route=identity,source='user_current_chat'))
    while True:
        check_admission()
        try:
            row,age=latest()
            if ((INFRA/'first-idle.json').is_file() and 0<=age<12 and row.get('ok') and row.get('idle_s',0)>120 and
                len(row.get('gpu_processes',[]))==1 and row['gpu_processes'][0].endswith(', VLLM::EngineCore') and
                all(row.get(k)==0 for k in ('in_flight','queue_depth','num_requests_running','num_requests_waiting','gpu_util'))):break
        except (FileNotFoundError,IndexError,json.JSONDecodeError): pass
        await asyncio.sleep(2)
    ctx=Today(identity,row['gpu_processes'][0])
    ctx.check_local_route()
    verify=read(INFRA/'models.json')
    if 'moe-a3b' not in str(verify):raise ValueError('Missing model evidence')
    save(attempt/'start-window.json',dict(route=ctx.identity,at=stamp(),sample=row,first_idle=read(INFRA/'first-idle.json')))
    os.environ['S2_FIELD_RELEASE']='offline-reviewed-dsh-ready-idle-verified'
    blocks=plan['blocks']
    cells=list(dict.fromkeys(f"{w['group']}-{w['version']}-{w['load']}" for w in blocks))
    for key,ws in groups(blocks).items():
        check_admission()
        w=ws[0];cell=f"{w['group']}-{w['version']}-{w['load']}"
        if all((RESULT/cell/x['id']/'end.json').is_file() for x in ws):continue
        work=workbench(cell,w['version'],3510+cells.index(cell))
        save(attempt/(key+'.json'),dict(work=str(work),at=stamp(),route=ctx.identity,source_waves=[x['source_wave'] for x in ws]))
        print(stamp(),key,'starting',flush=True)
        await execute(SimpleNamespace(block=key,waves=ws,prepared=work,browser='msedge',run_context=ctx,live=LIVE,result_root=RESULT))
        print(stamp(),key,'completed',flush=True)
    save(attempt/'complete.json',dict(at=stamp()))
if __name__=='__main__':
    if '--plan' in sys.argv:
        p=create_plan()
        print('plan',len(p['blocks']),sum(len(w['cases']) for w in p['blocks']),local_identity())
    else:asyncio.run(run())
