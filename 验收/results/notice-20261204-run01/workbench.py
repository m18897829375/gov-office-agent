"""Time the real form click through rendered task and capture its request and response."""
import datetime as dt
import json
import time
import sys
import os
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright
import httpx
from pathlib import Path
from replay import BASE, CASES, save
BASE=os.environ.get("NOTICE_BASE",BASE)
CASES=Path(os.environ.get("NOTICE_CASES",CASES))

folder=CASES/sys.argv[1]
if (folder/"started.json").exists():
    raise SystemExit("Case has already been submitted")
data=json.loads((folder/"input.json").read_text(encoding="utf-8"))
with sync_playwright() as pw:
    browser=pw.chromium.launch()
    page=browser.new_page()
    page.goto(BASE+"/#key=clerk-key")
    page.select_option("#scenario-select","S2")
    for field in ("issuing_agency","main_recipient","subject"):
        page.fill("#"+field,data["elements"][field])
    page.fill("#basis","\n".join(data["elements"]["basis"]))
    page.fill("#deadline",data["elements"].get("deadline",""))
    page.fill("#contact_name",data["elements"]["contact"]["name"])
    page.fill("#contact_phone",data["elements"]["contact"]["phone"])
    ref=data["references"][0]
    page.fill("#ref_title",ref["title"])
    page.fill("#ref_text",ref["text"])
    page.screenshot(path=str(folder/"workbench-input.png"))
    result={"case":folder.name,"start":dt.datetime.now(dt.timezone.utc).isoformat(),"attempts":1,"channel":"workbench Chromium form","browser_click":True}
    save(folder/"started.json",result)
    tic=time.monotonic()
    with page.expect_response(lambda r:r.request.method=="POST" and r.url.endswith("/v1/scenarios/tasks"),timeout=400000) as observed:
        page.click("#create-submit",no_wait_after=True)
    response=observed.value
    save(folder/"submitted.json",response.request.post_data_json)
    result.update(http=response.status,post_s=time.monotonic()-tic)
    if response.ok:
        page.wait_for_url("**/task.html?id=*",timeout=20000)
        task_id=parse_qs(urlparse(page.url).query)["id"][0]
        page.get_by_text(task_id,exact=False).first.wait_for(timeout=20000)
        result["wall_s"]=time.monotonic()-tic
        page.screenshot(path=str(folder/"workbench-task.png"))
        with httpx.Client(base_url=BASE,headers={"Authorization":"Bearer clerk-key"}) as cl:
            for suffix,label in [("","detail"),("/sessions","sessions")]:
                payload=cl.get("/v1/scenarios/tasks/"+task_id+suffix).json()
                save(folder/(label+".json"),payload)
                if label=="detail":
                    result["body"]={"task_id":task_id,"state":payload["state"],"revision":payload["current_revision"],**(payload.get("head") or {})}
    else:
        result["wall_s"]=time.monotonic()-tic
    save(folder/"result.json",result)
    print(folder.name,result["http"],result.get("body",{}).get("state"),result["wall_s"])

