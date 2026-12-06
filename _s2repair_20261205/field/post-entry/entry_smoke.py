"""Serve only approved sealed entry candidates, through the same browser→DSH→Pacer route."""
import argparse
import asyncio
import json
import msvcrt
import os
import subprocess
import sys
import time
from datetime import datetime,timezone
from pathlib import Path
import httpx
import psutil
from playwright.async_api import async_playwright

HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE))
from today import DAY,INFRA,Today,latest,local_identity
from runner import read,save,prepare,pacer_event_window,frozen
from design import digest
from cutoff import check_admission
from operation_check import audit

def stop_own(p,created):
    try:
        proc=psutil.Process(p.pid)
        if proc.create_time()!=created or Path(proc.cwd()).resolve()!=HERE: raise RuntimeError('Unverified entry workbench')
        kids=proc.children(recursive=True)
        for child in kids:
            try:child.terminate()
            except psutil.NoSuchProcess:pass
        proc.terminate()
        _,live=psutil.wait_procs(kids+[proc],timeout=5)
        for child in live:
            try:child.kill()
            except psutil.NoSuchProcess:pass
        _,left=psutil.wait_procs(live,timeout=3)
        if left:raise RuntimeError('Candidate workbench did not stop')
    except psutil.NoSuchProcess: pass

async def run(release_path):
    check_admission()
    pre=read(HERE/'post-entry/pre-registration-v2.json')
    gate=read(release_path)
    if gate.get('source')!='lead_after_formal_QA' or gate.get('plan_sha256')!=digest(HERE/'post-entry/pre-registration-v2.json') or gate.get('host')!='39924':
        raise RuntimeError('Actual post-QA release required')
    proof=Path(gate['qa_proof'])
    if digest(proof)!=gate['qa_proof_sha256']:raise RuntimeError('QA evidence changed')
    target=HERE/'post-entry'/('observation-'+str(time.time_ns()))
    target.mkdir()
    if not (DAY/'final').is_dir():raise RuntimeError('Original experiment not closed')
    lease=(HERE/'deployment/21641-campaign.lock').open('a+b')
    lease.seek(0);msvcrt.locking(lease.fileno(),msvcrt.LK_NBLCK,1)
    _,materials=frozen()
    fresh_infra=Path(gate['fresh_infra']).resolve()
    if fresh_infra==INFRA.resolve() or not fresh_infra.is_relative_to(INFRA.parent.resolve()):
        raise ValueError('Use an independently named post-QA monitoring directory')
    since=time.time()
    identity=local_identity()
    while True:
        check_admission()
        sample,age=latest(fresh_infra)
        if ((fresh_infra/'first-idle.json').is_file() and sample.get('ok') and 0<=age<12 and sample.get('idle_s',0)>120
                and len(sample.get('gpu_processes',[]))==1 and sample['gpu_processes'][0].endswith(', VLLM::EngineCore')):break
        await asyncio.sleep(2)
    ctx=Today(identity,sample['gpu_processes'][0],fresh_infra)
    save(target/'start.json',dict(at=time.time(),identity=ctx.identity,sample=sample,release_sha256=digest(release_path),cases=pre['case_ids']))
    for i,label in enumerate(pre['candidates']):
        check_admission();ctx.check_local_route()
        work=target/label;work.mkdir()
        port=3610+i
        cmd=[sys.executable,'-u',str(HERE/'post-entry/entry_runtime.py'),label,gate['candidate_sha256'][label],'--port',str(port),'--serve']
        with (work/'server.log').open('xb') as f:
            proc=subprocess.Popen(cmd,cwd=HERE,stdout=f,stderr=f,creationflags=subprocess.CREATE_NO_WINDOW)
        created=psutil.Process(proc.pid).create_time()
        save(work/'owner.json',dict(pid=proc.pid,created=created,argv=cmd))
        try:
            async with httpx.AsyncClient(trust_env=False,timeout=2) as client:
                for _ in range(70):
                    if proc.poll() is not None: raise RuntimeError('Candidate workbench exited')
                    try:
                        resp=await client.get(f'http://127.0.0.1:{port}/v1/scenarios/meta',headers={'Authorization':'Bearer clerk-key'})
                        meta=resp.raise_for_status().json()['engine']
                        if meta.get('ready') and meta.get('mock') is False:break
                    except httpx.HTTPError: pass
                    await asyncio.sleep(.5)
                else: raise RuntimeError('Candidate timeout')
            prepared=Path(meta['dsh_home']).parent/'prepared.json'
            prep=read(prepared)
            if prep['version']!=label or prep['manifest_sha256']!=gate['candidate_sha256'][label]:raise ValueError('Unexpected active candidate')
            active=Path(prep['home'])/'profiles/biz/cordis.patch.yml'
            sealed=Path(prep['approved_sealed_root'])/'harness-v1/dsh/profile/cordis.patch.yml'
            if digest(active)!=prep['profile_sha256'] or active.read_bytes()!=sealed.read_bytes().replace(b'http://127.0.0.1:6017/v1',b'http://127.0.0.1:6020/v1',1):
                raise ValueError('Candidate active Pacer profile differs')
            save(work/'binding.json',dict(prepared=str(prepared.parent),prepared_sha256=digest(prepared),host=ctx.identity))
            async with async_playwright() as pw:
                browser=await pw.chromium.launch(channel='msedge',args=['--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows'])
                cases=[work/k for k in pre['case_ids']]
                ops=await asyncio.gather(*(prepare(browser,f'http://127.0.0.1:{port}/',materials[case.name],case,capture_ui_evidence=True) for case in cases))
                ctx.check_before_wave({},False)
                start=time.time();save(work/'launch.json',dict(at=start))
                await asyncio.gather(*(op() for op in ops))
                end=time.time()
                await browser.close()
            save(work/'pacer-jobs.json',pacer_event_window(start,end))
            save(work/'operation-audit.json',[audit(case,Path(prep['runtime'])) for case in cases])
            save(work/'end.json',dict(at=end))
        finally:stop_own(proc,created)
    save(target/'complete.json',dict(at=time.time()))
    print(target)
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--release',required=True,type=Path)
    args=parser.parse_args()
    asyncio.run(run(args.release))
