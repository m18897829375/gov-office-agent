from pathlib import Path
import json
import os
from playwright.sync_api import sync_playwright
root=Path(os.environ.get("NOTICE_FORM_OUT",Path(__file__).resolve().parent))
with sync_playwright() as pw:
    browser=pw.chromium.launch()
    page=browser.new_page()
    posts=[]
    page.on("request",lambda r:posts.append(r.url) if r.method=="POST" else None)
    page.goto(os.environ.get("NOTICE_BASE","http://127.0.0.1:3192")+"/#key=clerk-key")
    page.select_option("#scenario-select","S2")
    for key,value in {"issuing_agency":"演练县人社局","main_recipient":"各服务窗口","subject":"服务演练"}.items():page.fill("#"+key,value)
    page.click("#create-submit")
    message=page.locator("#create-status").inner_text()
    assert "补齐联系人和电话" in message and not posts
    assert page.locator("#create-draft").is_enabled()
    assert page.locator("#contact_name").evaluate("(el) => el===document.activeElement")
    page.screenshot(path=str(root/"form-missing-contact.png"))
    (root/"form.json").write_text(json.dumps({"message":message,"create_requests":posts,"save_as_draft_enabled":True},ensure_ascii=False,indent=2),encoding="utf8")

