"""Exercise only submit paths on an isolated copy of a stopped Flash workbench."""
import argparse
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

import httpx
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client
from playwright.async_api import async_playwright

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]

def read(p):return json.loads(p.read_bytes())

def fingerprint(rt):
    paths=[p for p in rt.iterdir() if p.is_file() and (p.name.endswith((".db","-wal")) or p.name in ("audit.jsonl","review_audit.jsonl","mcp-links.ndjson"))]
    return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}

def reviews(rt,task):
    with closing(sqlite3.connect((rt/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
        return db.execute("select id,revision,action,state_after from reviews where task_id=? order by id",(task,)).fetchall()

async def run(work,out,new_cases=False,enabled_only=False):
    assert (work/"end.json").exists()
    prepared=read(work/"prepared.json")
    original=work/"runtime"
    initial=fingerprint(original)
    assert not out.exists()
    out.mkdir(parents=True)
    rt=out/"runtime";repo=Path(prepared["repo"])
    shutil.copytree(original,rt)
    home=out/"home"
    if enabled_only:
        home.mkdir()
    else:
        shutil.copytree(Path(prepared["home"])/"profiles",home/"profiles")
    candidates=read(work/"verified-cases.json")
    chosen=[]
    if enabled_only:
        pass
    elif new_cases:
        kinds={"hold-05":"核准工艺及修补对象清单","hold-09":"现场记录和实测结果","hold-13":"核准色标与挂点","hold-17":"核定数量和尺寸","hold-20":"实盘数量和差异记录"}
        for case,stratum in kinds.items():
            row=next(r for r in candidates if r["case"]==case)
            assert not row["sufficient"] and not row["dom_ready"] and row["dom_editable"]
            chosen.append((stratum,row))
    else:
        for stratum in ("title_only","inapplicable","no_reference"):
            row=next(r for r in candidates if r["stratum"]==stratum and not r["sufficient"] and not r["dom_ready"] and r["dom_editable"])
            chosen.append((stratum,row))
    enabled=[r for r in candidates if r["dom_ready"] and not r["same_revision_pending"]]
    route=read(ROOT/"_s2repair_20261205/field/day-20261206-39924/live/common-route.json")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
    base=f"http://127.0.0.1:{port}"
    keep={"PATH","PATHEXT","SYSTEMROOT","WINDIR","TEMP","TMP","USERPROFILE","APPDATA","LOCALAPPDATA","PROGRAMDATA","COMSPEC","SYSTEMDRIVE","HOMEDRIVE","HOMEPATH"}
    env={k:v for k,v in os.environ.items() if k.upper() in keep}
    env.update(GOV_SCENARIO_RUN_ROOT=str(rt),GOV_DSH_REPO=str(repo),GOV_DSH_HOME=str(home),GOV_DSH_PROFILE_NAME="biz",GOV_DSH_API_BASE=base,
               GOV_DSH_EXE=route["exe"],GOV_DSH_CLI=route["cli"],PYTHONUTF8="1",PYTHONDONTWRITEBYTECODE="1")
    cmd=[sys.executable,"-B","-u",str(HERE/"serve_submit_only.py"),str(repo),str(port)]
    result=dict(wave=work.name,scope="Isolated post-wave copy; no product generation or latency accounting",trials=[],eligible_enabled_buttons=len(enabled))
    sessions_before={p.name for p in (rt/"dsh").iterdir()}
    with (out/"server.log").open("xb") as log:
        proc=subprocess.Popen(cmd,cwd=repo,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        async with httpx.AsyncClient(trust_env=False,timeout=4,headers={"Authorization":"Bearer clerk-key"}) as client:
            for _ in range(80):
                try:
                    await client.get(base+"/v1/scenarios/meta");break
                except httpx.HTTPError:await asyncio.sleep(.25)
            else:raise RuntimeError("Copy server unavailable")
            local=dict(env,BIZ_API_BASE=base,BIZ_RUN_DIR=str(rt))
            params=StdioServerParameters(command=sys.executable,args=["-B",str(repo/"mcp/business_server.py")],env=local,cwd=str(repo))
            with (out/"mcp.log").open("w",encoding="utf8") as err:
                async with stdio_client(params,errlog=err) as (rx,tx), ClientSession(rx,tx) as session, async_playwright() as pw:
                    await session.initialize()
                    browser=await pw.chromium.launch(channel="msedge")
                    for strat,row in chosen+[("enabled",r) for r in enabled]:
                        task=row["task"];page=await browser.new_page()
                        await page.goto(base+"/task.html?id="+task)
                        await page.wait_for_function("typeof state!=='undefined' && state.task?.head && state.task.id===new URL(location.href).searchParams.get('id')")
                        dom=await page.evaluate("""() => {const b=document.querySelector('[data-action="submit"]');return {revision:state.task.current_revision,
                        ok:state.task.head.validation.ok,editable:state.task.allowed_actions.includes('revise'),enabled:!!b && !b.disabled && !!b.getClientRects().length,
                        pending:state.task.pending_review?.id||null,actor:state.me.user_id===state.task.created_by}}""")
                        assert dom["actor"] and not dom["pending"]
                        rev=dom["revision"];before=reviews(rt,task)
                        url=base+"/v1/scenarios/tasks/"+task+"/submit"
                        if strat!="enabled":
                            assert not dom["ok"] and dom["editable"], dom
                            if dom["enabled"]:
                                async with page.expect_response(lambda r:r.url==url and r.request.method=="POST",timeout=4000) as wait:
                                    await page.locator('[data-action="submit"]').click()
                                resp=await wait.value;http=resp.status;direct=await resp.json()
                            else:
                                resp=await client.post(url,json={"expected_revision":rev})
                                http=resp.status_code;direct=resp.json()
                            mcp=await session.call_tool("biz_draft_submit",{"task_id":task,"revision":rev})
                            mbody=json.loads(mcp.content[0].text)
                            after=reviews(rt,task)
                            assert http==409 and mbody.get("ok") is False and mbody["error"]["status"]==409 and before==after
                            result["trials"].append(dict(stratum=strat,task=task,dom=dom,direct_http=http,
                                direct_code=direct["error"]["code"],mcp_http=mbody["error"]["status"],mcp_code=mbody["error"]["code"],
                                mcp_request_id=mbody["error"]["http_request_id"],before=before,after=after))
                        else:
                            assert dom["ok"] and dom["enabled"]
                            async with page.expect_response(lambda r:r.url==url and r.request.method=="POST") as wait:
                                await page.locator('[data-action="submit"]').click()
                            response=await wait.value;after=reviews(rt,task)
                            delta=[a for a in after if a not in before]
                            assert response.status==200 and len(delta)==1 and delta[0][1]==rev and delta[0][3]=="pending_review"
                            result["trials"].append(dict(stratum=strat,task=task,dom=dom,click_http=response.status,before=before,after=after))
                        await page.close()
                    await browser.close()
    finally:
        proc.terminate();proc.wait(10)
    result["source_before"]=initial;result["source_after"]=fingerprint(original)
    result["new_native_sessions"]=sorted({p.name for p in (rt/"dsh").iterdir()}-sessions_before)
    evidence=(out/"server.log").read_bytes()
    result["generation_posts"]=evidence.count(b'"POST /v1/scenarios/tasks HTTP/')
    result["submit_409_access_entries"]=sum(b'/submit HTTP/' in line and b' 409 ' in line for line in evidence.splitlines())
    assert result["source_before"]==result["source_after"] and not result["new_native_sessions"] and result["generation_posts"]==0 and result["submit_409_access_entries"]==2*len(chosen)
    with (out/"result.json").open("x",encoding="utf8") as f:json.dump(result,f,ensure_ascii=False,indent=2)
    print("Verified on stopped workbench copy",work.name,"held 409",result["submit_409_access_entries"],"eligible actual buttons",len(enabled))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("work",type=Path);p.add_argument("out",type=Path)
    mode=p.add_mutually_exclusive_group()
    mode.add_argument("--new",action="store_true")
    mode.add_argument("--enabled-only",action="store_true")
    a=p.parse_args();asyncio.run(run(a.work.resolve(),a.out.resolve(),new_cases=a.new,enabled_only=a.enabled_only))



