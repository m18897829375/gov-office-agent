"""Click only pre-existing, validated submit buttons on private copies after campaign."""
import asyncio
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
sys.dont_write_bytecode=True
import httpx
from playwright.async_api import async_playwright
import psutil
from run import FIELD,save,read,stop,runner

def rows(rt,tid):
    with closing(sqlite3.connect((rt/'review.db').resolve().as_uri()+'?mode=ro',uri=True)) as db:
        return [list(r) for r in db.execute('select id,revision,action,state_after from reviews where task_id=? order by id',(tid,))]

async def check(work):
    cases=read(work/'verified-cases.json')
    only=[r for r in cases if r['ready_s'] is not None and not r['same_revision_pending']]
    result=dict(existing_same_rev_pending=sum(r['same_revision_pending'] for r in cases),
                validated_button_without_same_rev_pending=len(only),trials=[])
    out=FIELD/'button-probes'/work.name
    if (out/'result.json').is_file():
        prior=read(out/'result.json')
        assert {t['case'] for t in prior['trials']}=={r['case'] for r in only}
        assert all(t['original_unchanged'] and t['new_same_revision_pending'] for t in prior['trials'])
        if 'pacer_jobs_in_copy_window' not in prior and only:
            logstat=(out/'server.log').stat()
            prior['pacer_jobs_in_copy_window']=len(runner.pacer_event_window(logstat.st_ctime,logstat.st_mtime+.01))
            prior['window_source']='first server log creation through final write'
            (out/'result.json').write_text(json.dumps(prior,ensure_ascii=False,indent=2),encoding='utf8')
        return
    out.mkdir(parents=True,exist_ok=False)
    if not only:
        save(out/'result.json',result)
        return
    prep=read(work/'prepared.json')
    rt=out/'runtime'
    shutil.copytree(work/'runtime',rt)
    repo=Path(prep['repo']);home=out/'home'
    shutil.copytree(Path(prep['home'])/'profiles',home/'profiles')
    with socket.socket() as s:
        s.bind(('127.0.0.1',0));port=s.getsockname()[1]
    route=read(FIELD.parents[1]/'_s2repair_20261205/field/day-20261206-39924/live/common-route.json')
    env={k:v for k,v in os.environ.items() if k.upper() in {'PATH','PATHEXT','SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','COMSPEC','SYSTEMDRIVE','HOMEDRIVE','HOMEPATH'}}
    env.update(GOV_SCENARIO_RUN_ROOT=str(rt),GOV_DSH_REPO=str(repo),GOV_DSH_HOME=str(home),
        GOV_DSH_PROFILE_NAME='biz',GOV_DSH_API_BASE=f'http://127.0.0.1:{port}',GOV_DSH_EXE=route['exe'],
        GOV_DSH_CLI=route['cli'],PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
    cmd=[sys.executable,'-u',str(repo/'scripts/web_server.py'),'--host','127.0.0.1','--port',str(port),'--engine','dsh','--dsh-home',str(home)]
    start=time.time()
    with (out/'server.log').open('xb') as log:
        proc=subprocess.Popen(cmd,cwd=repo,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    owner=psutil.Process(proc.pid)
    try:
        base=f'http://127.0.0.1:{port}/'
        async with httpx.AsyncClient(trust_env=False,timeout=2) as client:
            for _ in range(60):
                try:
                    if (await client.get(base)).is_success:break
                except httpx.HTTPError:pass
                await asyncio.sleep(.5)
            else:raise RuntimeError('copy workbench unavailable')
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel='msedge')
            for r in only:
                tid=r['task'];rev=r['first_revision']
                source_before=rows(work/'runtime',tid)
                before=rows(rt,tid)
                assert before==source_before
                page=await browser.new_page()
                await page.goto(base+'task.html?id='+tid)
                btn=page.locator('[data-action="submit"]')
                await btn.wait_for(state='visible')
                snapshot=await page.evaluate("()=>({creator:state.task.created_by,user:state.me.user_id,rev:state.task.current_revision,ok:state.task.head.validation.ok})")
                assert snapshot['creator']==snapshot['user'] and snapshot['rev']==rev and snapshot['ok'] and await btn.is_enabled()
                async with page.expect_response(lambda x:x.request.method=='POST' and x.url.endswith('/'+tid+'/submit')) as pending:
                    await btn.click()
                response=await pending.value
                payload=await response.json()
                after=rows(rt,tid)
                source_after=rows(work/'runtime',tid)
                delta=[row for row in after if row not in before]
                result['trials'].append(dict(case=r['case'],task=tid,revision=rev,
                    same_actor=snapshot['creator']==snapshot['user'],http=response.status,
                    code=(payload.get('error') or {}).get('code'),before=before,after=after,
                    new_same_revision_pending=bool(len(delta)==1 and delta[0][1]==rev and delta[0][3] in ('submitted','pending_review','in_review','pending')),
                    original_unchanged=source_after==source_before))
                save(out/(tid+'-click.json'),result['trials'][-1])
                await page.close()
            await browser.close()
        result['pacer_jobs_in_copy_window']=len(runner.pacer_event_window(start,time.time()))
        save(out/'result.json',result)
    finally:stop(proc,owner)

async def main():
    assert (FIELD/'live/complete.json').is_file()
    for work in sorted((FIELD/'live').glob('[1-4]-*')):
        await check(work)
if __name__=='__main__':asyncio.run(main())
