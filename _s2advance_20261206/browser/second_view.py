"""Open the same already-delivered live GPU drafts in isolated DSH workbench copies.

No task-generation endpoint is called. Each viewport/arm launches N independent
browser contexts together. A failed original submission remains in the denominator.
"""
import argparse
import threading
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
import asyncio
from collections import Counter
from pathlib import Path
import shutil
import time

import httpx
import psutil
from playwright.async_api import async_playwright

from run import HERE, UI, deploy, read, save
from replay_provider import fingerprint
from pixel_probe import prove
from verify import query

LIVE=HERE.parent/'field/live'

def snapshot(wave,out):
    # Both an immutable completed ledger and the stopped original process are required.
    owner=read(wave/'owner.json')
    try: live=psutil.Process(owner['pid']).create_time()==owner['created']
    except psutil.NoSuchProcess: live=False
    if live:raise RuntimeError('Original wave is still running')
    rows=read(wave/'verified-cases.json')
    start=read(wave/'launch.json')
    assert [r['case'] for r in rows]==start['cases'] and len(rows)==int(wave.name.split('-')[-1])
    assert len(read(wave/'operation-audit.json'))==len(rows)
    src=wave/'runtime'
    dest=out/'snapshot'
    shutil.copytree(src,dest)
    hashes={}
    for original in src.rglob('*'):
        if original.is_file():
            rel=original.relative_to(src)
            h=fingerprint(original)
            assert h==fingerprint(dest/rel)
            hashes[str(rel)]=h
    save(out/'snapshot-sha256.json',hashes)
    return rows

async def view(browser,base,viewport,r,root,start,seen):
    path=root/r['case']
    path.mkdir()
    result=dict(case=r['case'],original_http=r['http_status'],task=r['task'],same_revision=None,body_visible=False,
                basis_expected=False,basis_visible=False,editor=False,state=None)
    if r['http_status']!=201 or not r['dom_body_matches_head']:
        result['missing_reason']='Original submission produced no verified browser draft'
        await start.wait()
        save(path/'result.json',result)
        return result
    orig=read(Path(r['timeline']).parent/'detail.json')['task']
    assert orig['id']==r['task'] and orig['current_revision']==r['first_revision']
    ctx=await browser.new_context(viewport={'width':viewport[0],'height':viewport[1]})
    page=await ctx.new_page()
    blocked=[]
    async def readonly(route):
        req=route.request
        if req.method not in ('GET','HEAD','OPTIONS') or not req.url.startswith(base+'/'):
            blocked.append([req.method,req.url])
            await route.abort()
        else:
            await route.continue_()
    await page.route('**/*',readonly)
    try:
        seen.append(r['case'])
        await start.wait()
        querystring='?id='+r['task']
        if r['response_generation_status']=='interrupted':
            querystring+='&recovered='+str(r['first_revision'])
        await page.goto(base+'/task.html'+querystring,wait_until='domcontentloaded',timeout=90000)
        await page.wait_for_function("typeof state!=='undefined' && state.task?.head?.content && (document.querySelector('#manual-content')?.value||document.querySelector('#content-pre')?.textContent)===state.task.head.content",timeout=90000)
        actual=await page.evaluate('state.task')
        assert all(actual[k]==orig[k] for k in ('id','current_revision','state')) and actual['head']['content']==orig['head']['content']
        assert actual['head']['content_digest']==orig['head']['content_digest'] and actual['head']['dsh_session_id']==orig['head']['dsh_session_id']
        # Let the task UI finish first-paint/layout settling, without scroll or focus.
        await page.wait_for_timeout(250)
        await prove(page,path,actual)
        ui=await page.evaluate(UI)
        notice=await page.locator('#generation-interrupted').all_text_contents()
        if r['response_generation_status']=='interrupted':
            assert notice and ('r'+str(actual['current_revision'])) in notice[0]
        ui['interrupted_notice']=notice
        status=await page.locator('#task-head dt').evaluate_all("els=>els.find(x=>x.textContent==='状态')?.nextElementSibling?.innerText")
        ui['status_text']=status
        save(path/'ui-evidence.json',ui)
        proof=read(path/'text-pixels.json')
        head=actual['head']
        expected=actual['state'] in ('draft','rejected') and any(x.get('field')=='basis' and x.get('message','').startswith('依据待补') for x in head['validation'].get('issues',[]))
        result.update(same_revision=actual['current_revision'],digest=head['content_digest'],session=head['dsh_session_id'],state=actual['state'],
                      body_visible=proof['visible'],basis_visible=any(m['unobscured_in_viewport'] for m in ui['basis_messages']),basis_expected=expected,
                      editor=ui['editable'],interrupted_notice=notice,status_text=status,unchanged_original=not blocked,viewport=ui['viewport'],blocked=blocked)
        assert not blocked and ui['viewport']['scroll_y']==0
        save(path/'result.json',result)
        return result
    finally:
        await ctx.close()

class UnexpectedModelRequest(BaseHTTPRequestHandler):
    def do_POST(self):
        with self.server.traffic.open('a',encoding='utf8') as f:
            f.write(self.path+'\n')
        self.send_error(503,'Generation disabled in read-only study')
    def log_message(self,*args):
        pass

async def main(args):
    if not (LIVE/'complete.json').is_file():
        raise RuntimeError('Wait for the entire live experiment to finish')
    started=time.time()
    wave=LIVE/args.wave
    folder=HERE/'second-view'/args.run
    folder.mkdir(parents=True,exist_ok=False)
    rows=snapshot(wave,folder)
    prep=read(wave/'prepared.json')
    manifest=Path(prep['manifest'])
    assert fingerprint(manifest)==prep['seal']
    ref=read(HERE/'candidate2-manifest.json')
    assert all(read(manifest)[name]==v['before'] for name,v in ref.items())
    offline=ThreadingHTTPServer(('127.0.0.1',0),UnexpectedModelRequest)
    offline.traffic=folder/'unexpected-model-traffic.jsonl'
    threading.Thread(target=offline.serve_forever,daemon=True).start()
    results={}
    try:
        async with async_playwright() as pw,httpx.AsyncClient(trust_env=False) as client:
            browser=await pw.chromium.launch(channel='msedge',args=['--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows'])
            for variant in ('baseline','candidate2'):
                dest=folder/variant
                dest.mkdir()
                shutil.copytree(folder/'snapshot',dest/'runtime')
                db=dest/'runtime/review.db'
                before=query(db,'select id,current_revision,state from review_tasks order by id')
                combo=HERE.parent/'delivery'
                if variant=='candidate2':
                    assert fingerprint(combo/'sha256.json')==read(combo/'seal.json')['manifest_sha256']
                src=combo/'candidate' if variant=='candidate2' else Path(prep['source'])
                files=combo/'sha256.json' if variant=='candidate2' else manifest
                save(dest/'sealed-source.json',dict(source=str(src),manifest=str(files),sha256=fingerprint(files)))
                proc,base=deploy(dest,variant,offline.server_port,src=src,source_manifest=files,sealed_overlay=True)
                try:
                    for _ in range(80):
                        if proc.poll() is not None:raise RuntimeError('Replica exited')
                        try:
                            meta=(await client.get(base+'/v1/scenarios/meta',headers={'Authorization':'Bearer clerk-key'})).raise_for_status().json()['engine']
                            if meta['ready'] and meta['mock'] is False:break
                        except httpx.HTTPError: pass
                        await asyncio.sleep(.25)
                    else:raise RuntimeError('Replica failed readiness')
                    for vp in [(1280,720),(1440,900)]:
                        key=variant+'-'+str(vp[0])
                        vp_root=dest/str(vp[0])
                        vp_root.mkdir()
                        event=asyncio.Event()
                        ready=[]
                        jobs=[asyncio.create_task(view(browser,base,vp,r,vp_root,event,ready)) for r in rows]
                        count=sum(r['http_status']==201 and r['dom_body_matches_head'] for r in rows)
                        while len(ready)<count:
                            for j in jobs:
                                if j.done() and j.exception():raise j.exception()
                            await asyncio.sleep(.03)
                        wave_start=time.time()
                        event.set()
                        sampled=await asyncio.gather(*jobs)
                        results[key]=dict(start_unix=wave_start,end_unix=time.time(),opened_contexts=count,denominator=len(rows),http_original=Counter(r['original_http'] for r in sampled),
                              body_visible=sum(r['body_visible'] for r in sampled),seen=sum(r['same_revision'] is not None for r in sampled),
                              basis_expected=sum(r['basis_expected'] for r in sampled),basis_visible=sum(r['basis_expected'] and r['basis_visible'] for r in sampled),
                              both=sum(r['basis_expected'] and r['basis_visible'] and r['body_visible'] and r['editor'] for r in sampled),
                              cases=sampled)
                    assert before==query(db,'select id,current_revision,state from review_tasks order by id')
                    assert not (folder/'unexpected-model-traffic.jsonl').exists()
                finally:
                    if proc.poll() is None:
                        owner=psutil.Process(proc.pid)
                        children=owner.children(recursive=True)
                        for p in children+[owner]:
                            try:p.terminate()
                            except psutil.NoSuchProcess:pass
                        psutil.wait_procs(children+[owner],timeout=5)
            await browser.close()
    finally:
        offline.shutdown()
        offline.server_close()
    for vp in (1280,1440):
        a,b=[results[v+'-'+str(vp)] for v in ('baseline','candidate2')]
        assert [(r['case'],r['same_revision'],r.get('digest')) for r in a['cases']]==[(r['case'],r['same_revision'],r.get('digest')) for r in b['cases']]
    save(folder/'clock.json',dict(start_unix=started,end_unix=time.time(),field_complete=read(LIVE/'complete.json')))
    save(folder/'summary.json',results)
    print(folder/'summary.json')

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--wave',required=True,choices=['2-candidate-5','3-candidate-20'])
    parser.add_argument('--run',required=True)
    asyncio.run(main(parser.parse_args()))
