"""One client creation per frozen input. Preserve first page content and audit snapshots."""
import datetime as dt
import hashlib
import json
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit
import httpx
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
BASE = "http://127.0.0.1:3281"
TASKS = "/v1/scenarios/tasks"
HIST = ROOT.parent / "notice-20261204-complete01" / "cases"
HOLD = ROOT.parent / "s2-first-draft-20261204-holdout" / "inputs"
HEAD = {"Authorization": "Bearer clerk-key"}

def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")

def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))

def sha(body):
    return hashlib.sha256(body.encode("utf8")).hexdigest()

def utc():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def fill_form(page,data):
    els=data["elements"]
    page.select_option("#doc_type",data["doc_type"])
    for field in ("issuing_agency","main_recipient","subject","deadline"):
        page.fill("#"+field,els.get(field,""))
    page.fill("#basis","\n".join(els["basis"]))
    for key in ("name","phone"):
        page.fill("#contact_"+key,els["contact"][key])
    for index,ref in enumerate(data["references"]):
        if index:
            page.click("#add-reference")
        row=page.locator("[data-reference-row]").nth(index)
        for key in ("doc_id","title","text"):
            row.locator("[data-field="+key+"]").fill(ref[key])

def run(name, browser):
    historical = name.startswith("complete-")
    source = (ROOT / "navigation-preflight-input.json" if name=="instrument-check" else (HIST if historical else HOLD) / name / "input.json")
    if not historical and name!="instrument-check":
        assert name in {"blind-08","blind-09","blind-10"}
        extra=ROOT.parent/"s2-first-draft-20261204-supplement-c"
        assert hashlib.sha256((extra/"manifest.json").read_bytes()).hexdigest()=="b801d397ef52b56c1791141b5420effffa476c6d601aa86443ef6651f196e1a8"
        source=extra/"inputs"/name/"input.json"
    data = read(source)
    dest = (ROOT / "instrument-check" if name=="instrument-check" else ROOT / "cases" / name)
    is_pause_marker=dest.is_dir() and [x.name for x in dest.iterdir()]==["observation-pause.txt"]
    dest.mkdir(parents=True,exist_ok=is_pause_marker)
    (dest / "input.json").write_bytes(source.read_bytes())
    page = browser.new_page()
    page.goto(BASE + "/#key=clerk-key")
    page.select_option("#scenario-select", "S2")
    client = httpx.Client(base_url=BASE, headers=HEAD, timeout=720)
    result = {"case":name,"channel":"Chromium form and natural task page navigation"}
    fill_form(page,data)
    tic = time.monotonic()
    elapsed = lambda: round(time.monotonic()-tic,3)
    responses=[]
    def capture(record):
        record["client_s"]=elapsed()
        responses.append(record)
        if record["method"]=="POST":
            save(dest/"first-response.json",record["body"])
            save(dest/"submitted.json",record["payload"])
            save(dest/"first-client-meta.json",{"http":record["status"],"observed_s":record["client_s"]})
        else:
            if not (dest/"first-browser-detail.json").exists():
                save(dest/"first-browser-detail.json",record["body"])
    page.expose_function("saveObservedFetch", capture)
    js="""() => {
      if (window.__r1observer) return;
      window.__r1observer=true;
      const original=window.fetch;
      window.fetch=async function(input,init) {
        const response=await original.apply(this,arguments);
        const method=(init && init.method) || "GET";
        const path=new URL(response.url).pathname;
        if ((method==="POST" && path==="/v1/scenarios/tasks") ||
            (method==="GET" && /^\/v1\/scenarios\/tasks\/[^/]+$/.test(path))) {
          const record={method,path,status:response.status,body:await response.clone().json()};
          if(method==="POST") record.payload=JSON.parse(init.body);
          await window.saveObservedFetch(record);
        }
        return response;
      };
    }"""
    page.add_init_script("("+js+")()")
    page.evaluate(js)
    tic=time.monotonic()
    result["start_utc"]=utc()
    save(dest/"started.json",result)
    try:
        with page.expect_response(lambda r:r.request.method=="POST" and r.url.endswith(TASKS),timeout=720000) as obs:
            page.click("#create-submit",no_wait_after=True)
        response=obs.value
        deadline=time.monotonic()+30
        while not any(v["method"]=="POST" for v in responses) and time.monotonic()<deadline:
            page.wait_for_timeout(50)
        posts=[v for v in responses if v["method"]=="POST"]
        assert len(posts)==1
        post=posts[0]
        payload=post["payload"]
        status=post["status"]
        body=post["body"]
        result.update(post_s=post["client_s"],http=status)
        save(dest/"submitted.json",payload)
        save(dest/"first-response.json",body)
        assert payload["input"]==data
        if status//100==2:
            task=body["task_id"]
            page.locator("#content-pre + .evidence-note").wait_for(timeout=30000)
            shown=page.locator("#content-pre").text_content()
            result.update(task_id=task,visible_r=int(page.locator("#revision-select").input_value()),visible_sha256=sha(shown),visible_s=elapsed(),note=page.locator("#content-pre + .evidence-note").inner_text())
            (dest/"first-visible.md").write_bytes(shown.encode("utf8"))
            first=next(v for v in responses if v["method"]=="GET")
            s=first["client_s"]
            detail=first["body"]
            save(dest/"first-browser-detail.json", detail)
            result.update(detail_s=s,pending_review=detail.get("pending_review"),head=detail.get("current_revision"),state=detail.get("state"))
            page.screenshot(path=str(dest/"first-visible.png"))
            for suffix,label in [("/revisions/1","r1"),("/sessions","sessions")]:
                resp=client.get(TASKS+"/"+task+suffix)
                save(dest/(label+".json"),resp.json())
            r1=read(dest/"r1.json")
            r1content=r1.get("content","")
            (dest/"r1.md").write_bytes(r1content.encode("utf8"))
            result.update(r1_sha256=sha(r1content),r1_validation=r1.get("validation",{}).get("ok"))
        else:
            page.screenshot(path=str(dest/"first-error.png"))
    except Exception as exc:
        result.update(error=type(exc).__name__+": "+str(exc)[:1200])
    finally:
        result["end_s"]=elapsed()
        save(dest/"result.json",result)
        print(name,result.get("http"),result.get("visible_r"),result.get("r1_validation"),result.get("visible_s"),result.get("error"),flush=True)
        client.close()
        page.close()

if __name__=="__main__":
    with sync_playwright() as p:
        b=p.chromium.launch()
        for name in sys.argv[1:]:
            run(name,b)
        b.close()
