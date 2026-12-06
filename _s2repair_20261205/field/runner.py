"""Browser-based field runner. Run a complete contiguous block on one prepared workbench."""
import argparse
import asyncio
import json
import os
import time
from pathlib import Path
import httpx
import sqlite3
from contextlib import closing

from design import HERE, digest, save
from cutoff import check_admission

def read(path):
    return json.loads(path.read_text('utf-8-sig'))

def frozen():
    assert digest(HERE/'manifest-v2.json') == (HERE/'manifest-v2.sha256').read_text('ascii')
    plan = read(HERE/'manifest-v2.json')
    assert digest(HERE/'materials-v2.json') == plan['materials_sha256']
    return plan['blocks'], {x['id']:x for x in read(HERE/'materials-v2.json')}

# Browser clock is Unix milliseconds on the submitting workstation, continuous across navigation.
OBS = """() => {
 const stamp=()=>performance.timeOrigin+performance.now();
 const send=(kind,data={})=>window.fieldEvent({kind,ms:stamp(),...data});
 document.addEventListener('click', e=>{if(e.target.closest('#create-submit'))send('submit')},true);
 const original=window.fetch;
 window.fetch=async function(input,init){
   const response=await original.apply(this,arguments);
   if((init?.method||'GET')==='POST' && new URL(response.url).pathname==='/v1/scenarios/tasks'){
      try{
        const payload=await response.clone().json();
        await send('http',{status:response.status,task_id:payload.task_id,response:payload});
      }catch(e){await send('http_capture_error',{error:String(e)});}
   }
   return response;
 };
 const seen=new Set();
 function once(k,data){if(!seen.has(k)){seen.add(k);send(k,data)}}
 function visible(e){return e && e.getClientRects().length && getComputedStyle(e).visibility!=='hidden'}
 function frame(){
  const t=typeof state==='undefined'?null:state.task;
  const e=document.querySelector('#manual-content'),p=document.querySelector('#content-pre');
  const body=visible(e)?e.value:visible(p)?p.textContent:'';
  const rev=Number(document.querySelector('#revision-select')?.value);
  if(t && rev===t.current_revision && t.head?.content===body && body.trim()){
    const d={task_id:t.id,rev,body,session_id:t.head.dsh_session_id,validation:t.head.validation};
    once('body',d);
    if(t.created_by===state.me?.user_id && t.allowed_actions?.includes('revise') && visible(e)&&!e.disabled&&!e.readOnly)once('editable',d);
    const btn=document.querySelector('[data-action="submit"]');
    if(t.head.validation?.ok && ((visible(btn)&&!btn.disabled)||
       (t.pending_review?.revision===rev&&state.displayedReview===t.pending_review.id)))once('ready',d);
  }
  requestAnimationFrame(frame);
 }
 requestAnimationFrame(frame);
}"""

async def fill_form(page,case):
    data = case['input']
    await page.select_option('#scenario-select','S2')
    await page.select_option('#doc_type',data['doc_type'])
    for key,val in data['elements'].items():
        if key=='contact':
            for k,v in val.items(): await page.fill('#contact_'+k,v)
        else: await page.fill('#'+key,'\n'.join(val) if isinstance(val,list) else val)
    for i, ref in enumerate(data.get('references',[])):
        if i: await page.click('#add-reference')
        row = page.locator('[data-reference-row]').nth(i)
        for k,v in ref.items(): await row.locator('[data-field="'+k+'"]').fill(v)
    actual=await page.evaluate("buildInput('S2')")
    if actual!=data: raise ValueError('form/input mismatch')
    return actual

async def prepare(browser, base, case, folder, capture_ui_evidence=False):
    ctx = await browser.new_context()
    events = []
    def record(event):
        events.append(event)
        with (folder/'timeline.jsonl').open('a',encoding='utf8') as f:
            f.write(json.dumps(event,ensure_ascii=False)+'\n')
    folder.mkdir(parents=True)
    await ctx.expose_binding('fieldEvent',lambda _,e:record(e))
    await ctx.add_init_script('('+OBS+')()')
    page = await ctx.new_page()
    def request_started(req):
        if req.url.endswith('/v1/scenarios/tasks') and req.method=='POST':
            body=req.post_data_json
            if body != dict(scenario='S2',input=case['input'],submit=True,assemble=True):
                raise ValueError('create request differs from frozen case')
            record(dict(kind='request',ms=time.time()*1000,idempotency_key=req.headers.get('idempotency-key')))
    page.on('request',request_started)
    await page.goto(base)
    await page.wait_for_function("typeof state!=='undefined' && state.me && state.meta?.engine?.mock===false")
    meta=await page.evaluate('state.meta.engine')
    if meta.get('kind')!='dsh' or not meta.get('ready') or not meta.get('dsh_home'):
        raise ValueError('Native DSH is not ready')
    save(folder/'engine.json',meta)
    actual=await fill_form(page,case)
    save(folder/'input.json',actual)
    async def submit():
        try:
            check_admission()
            def match(r): return r.url.endswith('/v1/scenarios/tasks') and r.request.method=='POST'
            async with page.expect_response(match,timeout=420000) as response:
                await page.click('#create-submit',no_wait_after=True)
            r=await response.value
            record(dict(kind='http_headers',ms=time.time()*1000,status=r.status))
            if r.ok:
                try:
                    await page.wait_for_function("""typeof state!=='undefined' && state.task?.id &&
                     ((document.querySelector('#manual-content')?.value||document.querySelector('#content-pre')?.textContent)===state.task?.head?.content)""",timeout=45000)
                    await page.wait_for_timeout(500)
                    detail=await page.evaluate("({task:state.task, me:state.me, meta:state.meta})")
                    save(folder/'detail.json',detail)
                except Exception as e:
                    record(dict(kind='dom_timeout',ms=time.time()*1000,error=str(e)))
            else: await page.wait_for_timeout(500)
            if capture_ui_evidence:
                ui=await page.evaluate("""() => {
                 function describe(e){
                   if(!e)return {present:false};
                   const rect=e.getBoundingClientRect();const shown=!!e.getClientRects().length && getComputedStyle(e).visibility!=='hidden';
                   return {present:true,displayed:shown,in_viewport:shown&&rect.bottom>0&&rect.top<innerHeight,
                           disabled:!!e.disabled,text:e.innerText||''};
                 }
                 function basisMessages(){
                   const found=[];const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
                   while(walker.nextNode()){
                     const n=walker.currentNode,el=n.parentElement;
                     if(!el || el.closest('script,style,template'))continue;
                     const text=n.textContent||'',re=/依据待补|依据不足|补充依据/g;
                     for(const match of text.matchAll(re)){
                       const range=document.createRange();range.setStart(n,match.index);range.setEnd(n,match.index+match[0].length);
                       const shown=!!el.getClientRects().length && getComputedStyle(el).visibility!=='hidden';
                       const rects=[...range.getClientRects()].filter(r=>r.width>0&&r.height>0);
                       const visibleRects=rects.filter(r=>r.right>0&&r.left<innerWidth&&r.top<innerHeight&&r.bottom>0);
                       const unobscured=shown&&visibleRects.some(r=>{
                         const x=(Math.max(0,r.left)+Math.min(innerWidth,r.right))/2,y=(Math.max(0,r.top)+Math.min(innerHeight,r.bottom))/2;
                         const hit=document.elementFromPoint(x,y);
                         return !!hit&&(el.contains(hit)||hit.contains(el));
                       });
                       found.push({text:text.trim(),matched:match[0],displayed:shown&&rects.length>0,
                                   in_viewport:shown&&visibleRects.length>0,unobscured_in_viewport:unobscured});
                     }
                   }
                   return found;
                 }
                 const t=typeof state==='undefined'?null:state.task;
                 return {basis_messages:basisMessages(),viewport:{width:innerWidth,height:innerHeight,scroll_y:scrollY},
                    head_validation:t?.head?.validation||null,ms:performance.timeOrigin+performance.now(),task_id:t?.id||null,
                    selected_revision:document.querySelector('#revision-select')?.value||null,
                    pending_review:t?.pending_review||null,allowed_actions:t?.allowed_actions||[],
                    submit_button:describe(document.querySelector('[data-action="submit"]')),
                    editor:describe(document.querySelector('#manual-content')),action_status:describe(document.querySelector('#action-status')),
                    notes:[...document.querySelectorAll('.evidence-note')].map(describe)};
                }""")
                save(folder/'ui-evidence.json',ui)
            await page.screenshot(path=str(folder/'screen.png'))
        except Exception as exc:
            record(dict(kind='failure',ms=time.time()*1000,error=str(exc)))
        finally:
            await ctx.close()
            save(folder/'end.json',dict(at=time.time()))
    return submit

def groups(blocks):
    out={}
    for b in blocks:
        out.setdefault(b['id'].rsplit('-',1)[0],[]).append(b)
    return out

def pacer_event_window(start,end):
    db=Path.home()/'Desktop/workspace/pacer/pacer.db'
    with closing(sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)) as c:
        c.row_factory=sqlite3.Row
        return [dict(row) for row in c.execute(
            'select request_id, tier, status, enqueue_ts, release_ts, done_ts, path from tasks where enqueue_ts between ? and ? order by enqueue_ts',(start,end))]

def verify_route(prep):
    route=prep['route']['pacer']
    home=Path(prep['home'])/'profiles/biz/cordis.patch.yml'
    template=Path(prep['repo'])/'dsh/profile/cordis.patch.yml'
    sealed=HERE.parent/prep['version']/'harness-v1/dsh/profile/cordis.patch.yml'
    if digest(sealed)!=prep.get('sealed_profile_template_sha256'):
        raise ValueError('Sealed deployment template differs')
    if sealed.read_bytes().replace(b'http://127.0.0.1:6017/v1',route.encode(),1)!=template.read_bytes():
        raise ValueError('Deployment changed bytes beyond the common model endpoint')
    if home.read_bytes()!=template.read_bytes() or digest(home)!=prep['profile_sha256']:
        raise ValueError('The deployed template or active DSH model route changed')
    if route!='http://127.0.0.1:6020/v1' or ('baseURL: '+route) not in home.read_text('utf8'):
        raise ValueError('The common resident Pacer route is missing')

async def execute(a):
    from playwright.async_api import async_playwright
    blocks,materials=frozen()
    sets=groups(blocks)
    waves=a.waves if getattr(a,'waves',None) else sets[a.block]
    prep=read(a.prepared/'prepared.json')
    if prep['version']!=waves[0]['version']: raise ValueError('wrong snapshot')
    live=getattr(a,'live',HERE.parent/'live')
    if a.prepared.resolve().parent!=live.resolve() or prep['route']!=read(live/'common-route.json'):
        raise ValueError('common route mismatch')
    port=prep['argv'][prep['argv'].index('--port')+1]
    base='http://127.0.0.1:'+port+'/'
    if os.environ.get('S2_FIELD_RELEASE')!='offline-reviewed-dsh-ready-idle-verified':
        raise ValueError('field release and verified idle window required')
    today=getattr(a,'run_context',None)
    if today:
        today.check_local_route()
        root=a.result_root
    else:
        from local_ready import signal
        marker=Path(os.environ.get('S2_FIELD_READY_MARKER', HERE.parents[1]/'GPU-ENV-READY.md'))
        notice=signal(Path(os.environ['LOCALAPPDATA'])/'Codex/DshEvents/status.sqlite',marker)
        release=read(HERE/'user-release.json') if (HERE/'user-release.json').is_file() else {}
        explicit=(release.get('source')=='user_current_chat' and release.get('instance')=='21641'
                  and release.get('model')=='moe-a3b' and release.get('engine_port')==6017)
        if not (explicit or notice['dsh_ready']): raise ValueError('No matching readiness confirmation')
        root=HERE/'live-results'
    root.mkdir(exist_ok=True)
    first=waves[0]
    cell=root/f"{first['group']}-{first['version']}-{first['load']}"
    cell.mkdir(exist_ok=True)
    binding=cell/'binding.json'
    from datetime import datetime
    local=datetime.now().astimezone()
    ident=dict(prepared=str(a.prepared.resolve()),prepared_sha256=digest(a.prepared/'prepared.json'),
               db_timezone=local.tzname(),db_utc_offset_s=int(local.utcoffset().total_seconds()))
    if today: ident['route_identity']=today.identity
    if not binding.exists(): save(binding,ident)
    if read(binding)!=ident: raise ValueError('cell changed workbench')
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(channel=a.browser,args=['--disable-background-timer-throttling','--disable-renderer-backgrounding','--disable-backgrounding-occluded-windows'])
        active=[]
        epoch=None
        staged=[]
        for w in waves:
            check_admission()
            wave=cell/w['id']
            if (wave/'end.json').exists(): continue
            if wave.exists(): raise ValueError('interrupted wave: retain original and reconcile before resuming')
            wave.mkdir()
            ops=await asyncio.gather(*(prepare(browser,base,materials[c],wave/f'{i:02}-{c}') for i,c in enumerate(w['cases'])))
            staged.append((w,wave,ops))
        if not staged:
            await browser.close()
            return
        status_url=prep['route']['pacer'].removesuffix('/v1')+'/queue/status'
        async with httpx.AsyncClient(trust_env=False) as client:
            probe=(await client.get(status_url)).raise_for_status().json()
        if probe['max_in_flight']!=16 or probe['effective_max_in_flight'] not in (12,16) or 'cold_mode' not in probe:
            raise ValueError('unexpected adaptive Pacer config')
        for w,wave,ops in staged:
            verify_route(prep)
            for folder in wave.iterdir():
                if folder.is_dir() and Path(read(folder/'engine.json')['dsh_home']).resolve()!=Path(prep['home']).resolve():
                    raise ValueError('workbench DSH does not match prepared snapshot')
            if w['offset_s'] is None:
                await asyncio.gather(*active)
                active=[]
                async with httpx.AsyncClient(trust_env=False) as client:
                    for _ in range(420):
                        resp=await client.get(prep['route']['pacer'].removesuffix('/v1')+'/queue/status')
                        resp.raise_for_status()
                        q=resp.json()
                        if q['queue_depth']==0 and q['in_flight']==0: break
                        await asyncio.sleep(1)
                    else: raise RuntimeError('Pacer did not drain')
            elif epoch is not None:
                await asyncio.sleep(max(0,epoch+w['offset_s']-time.monotonic()))
            check_admission()
            if today: today.check_before_wave(w, bool(active) and w['offset_s'] is not None)
            if epoch is None: epoch=time.monotonic()
            save(wave/'launch.json',dict(at=time.time(),prior_active=sum(not x.done() for x in active if x.get_name()=="submission"),offset_actual_s=time.monotonic()-epoch))
            async def monitor(path,stop):
                async with httpx.AsyncClient(trust_env=False,timeout=3) as client:
                    with (path/'pacer.jsonl').open('x',encoding='utf8') as log:
                        while not stop.is_set():
                            try: q=(await client.get(status_url)).raise_for_status().json()
                            except Exception as exc: q={'error':str(exc)}
                            log.write(json.dumps(dict(ms=time.time()*1000,pacer=q),ensure_ascii=False)+'\n')
                            log.flush()
                            try: await asyncio.wait_for(stop.wait(),1)
                            except asyncio.TimeoutError: pass
            tasks=[asyncio.create_task(op(),name="submission") for op in ops]
            async def endwave(batch,path):
                stop=asyncio.Event()
                watcher=asyncio.create_task(monitor(path,stop))
                try: await asyncio.gather(*batch)
                finally:
                    stop.set()
                    await watcher
                end=time.time()
                start=read(path/'launch.json')['at']
                save(path/'pacer-window-jobs.json',pacer_event_window(start,end))
                save(path/'end.json',dict(at=end))
            active+=tasks
            active.append(asyncio.create_task(endwave(tasks,wave)))
        await asyncio.gather(*active)
        await browser.close()

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('block')
    ap.add_argument('prepared',type=Path)
    ap.add_argument('--browser',default='msedge')
    asyncio.run(execute(ap.parse_args()))


