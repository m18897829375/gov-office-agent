"""Reproduce paired local DSH/desktop Edge runs with archived synthetic cases."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

import httpx
import psutil
from playwright.async_api import async_playwright
from replay_provider import Responder, read, fingerprint

sys.dont_write_bytecode=True
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
OLD=ROOT/'_s2repair_20261205'
ENTRY=OLD/'entryfix-20261206'
FIELD=OLD/'field'
ARCHIVE=FIELD/'post-entry/observation-1796531240579379800'
sys.path[:0]=[str(FIELD),str(FIELD/'post-entry')]
from runner import fill_form, OBS
from causal_review import analyze

def save(path,data):
    path.write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf8')

def source(key):
    if key=='repeat-34':
        row=next(s for a in read(OLD/'qa/field-independent/day-20261206/field34-write-chain.json') for s in a['sessions'] if len(s['writes'])==24)
        return Path(row['folder'])/'session.v4.jsonl',read(ARCHIVE/'C-entry/field-34/input.json')
    version='D-debug4' if key.startswith('diag') or key=='positive-13' else 'C-entry'
    if key=='positive-13':key='field-13'
    row=next(r for r in read(ARCHIVE/version/'causal-review.json') if r['case']==key)
    return Path(row['session_evidence'][0]['path']).with_name('session.v4.jsonl'),read(ARCHIVE/version/key/'input.json')

def deploy(folder,label,model_port,src=None,source_manifest=None,sealed_overlay=False):
    src=src or ENTRY/'D-debug4'
    work=folder/'work'
    repo=work/'harness-v1'
    manifest=read(source_manifest or ENTRY/'qa/D-debug4/sha256.json')
    patch=read(HERE/'candidate-manifest.json')
    if not sealed_overlay:
        assert manifest[patch['path']]==patch['before']
    overlay=read(HERE/'candidate2-manifest.json') if label=='candidate2' else {patch['path']:patch} if label=='candidate' else {}
    if sealed_overlay:
        overlay={}
    for rel,h in manifest.items():
        origin=src/rel
        assert fingerprint(origin)==h
        if rel in overlay:
            assert h==overlay[rel]['before']
            origin=HERE/label/rel
            assert fingerprint(origin)==overlay[rel]['after']
        dest=work/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(origin,dest)
    port_socket=socket.socket()
    port_socket.bind(('127.0.0.1',0))
    port=port_socket.getsockname()[1]
    port_socket.close()
    route=read(FIELD/'day-20261206-39924/live/common-route.json')
    assert fingerprint(Path(route['exe']))==route['exe_sha256']
    home=folder/'home'
    runtime=folder/'runtime'
    allow={'PATH','PATHEXT','SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','PROGRAMDATA','COMSPEC','SYSTEMDRIVE','HOMEDRIVE','HOMEPATH'}
    env={k:v for k,v in os.environ.items() if k.upper() in allow}
    env.update(MOE_A3B_API_KEY='offline-local-replay',GOV_DSH_EXE=route['exe'],GOV_DSH_CLI=route['cli'],GOV_DSH_REPO=str(repo),GOV_DSH_HOME=str(home),GOV_DSH_PROFILE_NAME='biz',GOV_SCENARIO_RUN_ROOT=str(runtime),GOV_DSH_API_BASE=f'http://127.0.0.1:{port}',PYTHONUTF8='1',PYTHONDONTWRITEBYTECODE='1')
    profile=repo/'dsh/profile/cordis.patch.yml'
    raw=profile.read_bytes()
    assert raw.count(b'http://127.0.0.1:6017/v1')==1
    profile.write_bytes(raw.replace(b'http://127.0.0.1:6017/v1',f'http://127.0.0.1:{model_port}/v1'.encode()))
    subprocess.run([sys.executable,str(repo/'dsh/setup_home.py'),'--home',str(home)],cwd=repo,env=env,check=True,stdout=subprocess.DEVNULL)
    assert (home/'profiles/biz/cordis.patch.yml').read_bytes()==profile.read_bytes()
    argv=[sys.executable,str(repo/'scripts/web_server.py'),'--host','127.0.0.1','--port',str(port),'--engine','dsh','--dsh-home',str(home)]
    save(folder/'prepared.json',dict(version=label,repo=str(repo),runtime=str(runtime),argv=argv,profile_sha256=fingerprint(profile),exe_sha256=route['exe_sha256'],cli_sha256=fingerprint(Path(route['cli_container'])),model_endpoint=f'http://127.0.0.1:{model_port}/v1',files=len(manifest),app_js_sha256=fingerprint(repo/'web/app.js')))
    save(folder/'binding.json',dict(prepared=str(folder)))
    log=(folder/'server.log').open('xb')
    try:
        proc=subprocess.Popen(argv,cwd=repo,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    finally:
        log.close()
    return proc,f'http://127.0.0.1:{port}'

UI="""() => {
const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT), found=[];
while(walker.nextNode()){
 const n=walker.currentNode,e=n.parentElement;
 if (!e||e.closest('script,style,template'))continue;
 for(const m of n.textContent.matchAll(/依据待补/g)){
 const range=document.createRange();range.setStart(n,m.index);range.setEnd(n,m.index+4);
 const rects=[...range.getClientRects()].filter(r=>r.width>0 && r.height>0);
 const visible=rects.filter(r=>r.top>=0&&r.left>=0&&r.bottom<=innerHeight&&r.right<=innerWidth);
 const hit=visible.some(r=>[0.15,0.5,0.85].every(f=>e.contains(document.elementFromPoint(r.left+r.width*f,r.top+r.height/2))));
 found.push({matched:m[0],rects:rects.map(r=>r.toJSON()),unobscured_in_viewport:hit,field:e.closest('#task-head')?'task-head':'other'});
 }}
const t=state.task;
return {basis_messages:found,viewport:{width:innerWidth,height:innerHeight,scroll_y:scrollY},
 pending_review:t?.pending_review||null,head_validation:t?.head?.validation||null,
 editable:!!document.querySelector('#manual-content:not(:disabled):not([readonly])'),
 submit_button:!!document.querySelector('[data-action="submit"]')};
}"""

async def exercise(browser,base,provider,key,folder,client,viewport):
    transcript,data=source(key)
    provider.activate(key,transcript)
    folder.mkdir()
    save(folder/'source.json',dict(path=str(transcript),sha256=fingerprint(transcript),steps=len(provider.recorded),original_task=provider.original_task))
    save(folder/'input.json',data)
    ctx=await browser.new_context(viewport=dict(width=viewport[0],height=viewport[1]))
    def record(e):
        with (folder/'timeline.jsonl').open('a',encoding='utf8') as f:
            f.write(json.dumps(e,ensure_ascii=False)+'\n')
    await ctx.expose_binding('fieldEvent',lambda _,e:record(e))
    await ctx.add_init_script('('+OBS+')()')
    page=await ctx.new_page()
    try:
        await page.goto(base)
        await page.wait_for_function("typeof state!=='undefined' && state.me && state.meta?.engine?.ready")
        save(folder/'engine.json',await page.evaluate('state.meta.engine'))
        await fill_form(page,dict(input=data))
        async with page.expect_response(lambda r:r.url.endswith('/v1/scenarios/tasks') and r.request.method=='POST',timeout=180000) as future:
            await page.click('#create-submit',no_wait_after=True)
        resp=await future.value
        req=resp.request
        assert req.post_data_json==dict(scenario='S2',input=data,submit=True,assemble=True)
        record(dict(kind='request',ms=time.time()*1000,idempotency_key=req.headers['idempotency-key']))
        answer=await resp.json()
        save(folder/'response.json',dict(status=resp.status,body=answer))
        if resp.ok:
            await page.wait_for_function("typeof state!=='undefined' && state.task?.id && state.task?.head?.content && (document.querySelector('#manual-content')?.value||document.querySelector('#content-pre')?.textContent)===state.task.head.content")
            await page.wait_for_timeout(250)
            detail=await page.evaluate("({task:state.task,me:state.me,meta:state.meta})")
            save(folder/'detail.json',detail)
        if resp.ok:
            from pixel_probe import prove
            await prove(page,folder,detail['task'])
        ui=await page.evaluate(UI)
        save(folder/'ui-evidence.json',ui)
        await page.screenshot(path=str(folder/'screen.png'),animations='disabled')
        if key in ('diag-02','diag-06') and resp.ok:
            t=detail['task']
            assert ui['editable']
            editor=page.locator('#manual-content')
            original=await editor.input_value()
            await editor.fill(original+'（人工核对）')
            assert (await editor.input_value()).endswith('（人工核对）')
            await editor.fill(original)
            submit=f"/v1/scenarios/tasks/{t['id']}/submit"
            async with page.expect_response(lambda r:r.url.endswith(submit) and r.request.method=='POST') as gate:
                await page.locator('[data-action="submit"]').click()
            direct=await gate.value
            hdr={'Authorization':'Bearer clerk-key'}
            via=await client.post(base+submit,headers=hdr,json={'gateway':True,'expected_revision':t['current_revision']})
            outsider=await client.post(base+submit,headers={'Authorization':'Bearer reviewer-key'},json={'expected_revision':t['current_revision']})
            final=await client.post(base+f"/v1/scenarios/tasks/{t['id']}/finalize",headers=hdr)
            final_task=(await client.get(base+f"/v1/scenarios/tasks/{t['id']}",headers=hdr)).json()
            save(folder/'gates.json',dict(editor_roundtrip=True,direct=[direct.status,await direct.json()],gateway=[via.status_code,via.json()],reviewer_submit=[outsider.status_code,outsider.json()],draft_finalize=[final.status_code,final.json()],state=final_task.get('state'),pending=final_task.get('pending_review')))
            assert direct.status==via.status_code==409 and outsider.status_code in (403,409) and final.status_code in (403,409)
            assert final_task['state']=='draft' and not final_task.get('pending_review')
        if key=='positive-13':
            t=detail['task']
            assert t['state']=='pending_review' and t['pending_review']['revision']==t['current_revision']
            hdr={'Authorization':'Bearer clerk-key'}
            reviewer={'Authorization':'Bearer reviewer-key'}
            decide=base+'/v1/scenarios/reviews/'+t['pending_review']['id']+'/decide'
            finish=base+'/v1/scenarios/tasks/'+t['id']+'/finalize'
            denied=await client.post(decide,headers=hdr,json={'decision':'approve'})
            premature=await client.post(finish,headers=hdr)
            approved=await client.post(decide,headers=reviewer,json={'decision':'approve'})
            finalized=await client.post(finish,headers=hdr)
            outcomes={'self_approval':[denied.status_code,denied.json()],'before_approval_finalize':[premature.status_code,premature.json()],'human_approval':[approved.status_code,approved.json()],'after_approval_finalize':[finalized.status_code,finalized.json()]}
            save(folder/'human-review.json',outcomes)
            assert denied.status_code==403 and premature.status_code==409 and approved.status_code==finalized.status_code==200
        print(folder.parent.name,key,resp.status,sum(m['unobscured_in_viewport'] for m in ui['basis_messages']),flush=True)
    finally:
        await ctx.close()

async def main(args):
    target=HERE/'runs'/args.run
    target.mkdir(parents=True,exist_ok=False)
    provider=Responder(target/'provider.jsonl')
    provider.peer_thread.start()
    try:
        async with async_playwright() as pw,httpx.AsyncClient(trust_env=False,timeout=10) as client:
            browser=await pw.chromium.launch(channel='msedge',headless=True)
            for label in args.labels:
                folder=target/label
                folder.mkdir()
                proc,base=deploy(folder,label,provider.server_port)
                try:
                    for _ in range(80):
                        if proc.poll() is not None:raise RuntimeError('web_server exited')
                        try:
                            meta=(await client.get(base+'/v1/scenarios/meta',headers={'Authorization':'Bearer clerk-key'})).raise_for_status().json()['engine']
                            if meta['ready'] and meta['mock'] is False:break
                        except httpx.HTTPError:pass
                        await asyncio.sleep(.25)
                    else:raise RuntimeError('DSH readiness timeout')
                    for key in args.cases:
                        await exercise(browser,base,provider,key,folder/key,client,args.viewport)
                    evidence=analyze(folder,args.cases)
                    save(folder/'causal-review.json',evidence)
                finally:
                    parent=psutil.Process(proc.pid) if proc.poll() is None else None
                    if parent:
                        children=parent.children(recursive=True)
                        for p in children+[parent]:
                            try:p.terminate()
                            except psutil.NoSuchProcess:pass
                        psutil.wait_procs(children+[parent],timeout=5)
            await browser.close()
    finally:
        provider.shutdown()
        provider.server_close()

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--run',required=True)
    p.add_argument('--viewport',nargs=2,type=int,default=[1280,720])
    p.add_argument('--labels',nargs='+',choices=['baseline','candidate','candidate2'],default=['baseline','candidate'])
    p.add_argument('--cases',nargs='+',default=['diag-02','diag-06','diag-04','field-13','field-34','repeat-34','positive-13'])
    asyncio.run(main(p.parse_args()))
