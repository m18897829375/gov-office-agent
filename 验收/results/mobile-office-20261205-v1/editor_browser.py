"""Exercise unsaved editing, material previews and version-specific approval in Chromium (fixture)."""
from contextlib import closing
from pathlib import Path
import json, os, socket, sys, tempfile, threading, time
import httpx, uvicorn
from playwright.sync_api import expect,sync_playwright
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]/"harness-v1"
sys.path[:0]=[str(ROOT),str(ROOT/"src")]
from scripts.web_server import build_app

def check(url, out):
    api=httpx.Client(base_url=url,headers={"Authorization":"Bearer clerk-key"})
    data=json.loads((ROOT/"scenarios/e2e/fixtures/s2_demo.json").read_text(encoding="utf8"))["input"]
    ref=data.pop("references")[0]
    from scenarios.word_export import final_word
    from io import BytesIO
    from zipfile import ZipFile,ZIP_DEFLATED
    from xml.etree import ElementTree as ET
    doc=BytesIO()
    with ZipFile(BytesIO(final_word(ref["text"],{}))) as original, ZipFile(doc,"w",ZIP_DEFLATED) as new:
        for filename in original.namelist():
            payload=original.read(filename)
            if filename=="word/document.xml":
                ns="{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
                root=ET.fromstring(payload)
                body=root.find(ns+"body")
                table=ET.Element(ns+"tbl");body.insert(len(body)-1,table)
                node=table
                for tag in ("tr","tc","p","r","t"):node=ET.SubElement(node,ns+tag)
                node.text="附件表格材料"
                payload=ET.tostring(root,encoding="utf-8",xml_declaration=True)
            new.writestr(filename,payload)
    with sync_playwright() as pw:
        browser=pw.chromium.launch()
        page=browser.new_page(viewport={"width":1366,"height":900})
        errors=[];page.on("pageerror",lambda e:errors.append(str(e)))
        page.goto(url)
        page.locator("#lib-upload").set_input_files({"name":ref["title"]+".docx","mimeType":"application/vnd.openxmlformats-officedocument.wordprocessingml.document","buffer":doc.getvalue()})
        page.locator("#lib-save").click()
        expect(page.locator("#lib-items")).to_contain_text(ref["title"])
        item=api.get("/v1/library").json()["items"][0]
        page.locator("#lib-items input[type=checkbox]").check()
        page.locator("#lib-compose").click()
        expect(page.locator("#lib-selection")).to_contain_text("v1")
        fields=data["elements"]
        for key in ("issuing_agency","main_recipient","subject","deadline"):
            page.locator("#"+key).fill(fields[key])
        page.locator("#basis").fill("\n".join(fields["basis"]))
        page.locator("#contact_name").fill(fields["contact"]["name"])
        page.locator("#contact_phone").fill(fields["contact"]["phone"])
        page.locator("#create-draft").click()
        page.wait_for_url("**/task.html?id=*")
        tid=page.url.split("id=")[-1];task=f"/v1/scenarios/tasks/{tid}"
        page.goto(url+"/task.html?id="+tid)
        editor=page.locator("#manual-content");expect(editor).to_be_visible()
        expect(page.locator(".document-sources")).to_contain_text("附件表格材料")
        original_ref=api.get(task).json()["head"]["input_snapshot"]["references"][0]
        raw_url=f"{task}/revisions/1/sources/{original_ref['doc_id']}"
        assert api.get(raw_url).content==doc.getvalue()
        old=editor.input_value(); changed=old.replace("现将","经研究，现将") if "现将" in old else old+"\n"
        if changed==old:changed=old+"\n"
        editor.fill(changed)
        page.locator('[data-action="submit"]').click()
        expect(page.locator("#action-status")).to_contain_text("尚未保存")
        assert api.get(task).json()["state"]=="draft"
        api.put("/v1/library/"+item["id"],params={"name":ref["title"]+".txt","expected":1},content=(ref["text"]+"\n补充第二版").encode()).raise_for_status()
        page.get_by_text("检查材料新版",exact=True).click()
        page.locator(".document-sources summary").filter(has_text="已有 v2").click()
        expect(page.locator(".document-sources")).to_contain_text("补充第二版")
        page.get_by_text("采用新版并重新校验",exact=True).click()
        assert editor.input_value()==changed and api.get(task).json()["current_revision"]==1
        # Call the same reload callback used by SSE deliveries.
        page.evaluate("loadTask()")
        assert editor.input_value()==changed
        box=editor.bounding_box();right=page.locator(".document-sources").bounding_box()
        assert box["x"]+box["width"]<=right["x"]+1,(box,right)
        page.screenshot(path=out/"desktop-edit.png")
        page.get_by_text("保存为新草稿",exact=True).click()
        expect(page.locator("#revision-select")).to_have_value("2")
        page.get_by_text("采用新版并重新校验",exact=True).click()
        expect(page.locator("#revision-select")).to_have_value("3")
        assert api.get(task).json()["head"]["content"]==changed
        page.locator('[data-action="submit"]').click()
        expect(page.locator("#task-head")).to_contain_text("待审核")
        mob=browser.new_context(**pw.devices["Pixel 7"])
        mob.add_init_script("localStorage.setItem('gov_key','reviewer-key')")
        phone=mob.new_page();phone.goto(url+"/task.html?id="+tid)
        expect(phone.locator('[data-action="approve"]')).to_be_visible()
        phone.locator("#revision-select").select_option("1")
        expect(phone.locator('[data-action="approve"]')).to_have_count(0)
        phone.locator('[data-action="pending-version"]').click()
        expect(phone.locator("#revision-select")).to_have_value("3")
        phone.locator('[data-action="reject"]').click();phone.locator("#reject-code").select_option(label="其他")
        phone.locator("#reject-text").fill("请写明报到地点。");phone.locator("#reject-confirm").click()
        expect(phone.locator("#task-head")).to_contain_text("已驳回")
        phone.screenshot(path=out/"mobile-review.png")
        page.reload();expect(page.locator("#reviews-table")).to_contain_text("请写明报到地点。")
        file_url="/v1/library/"+item["id"]
        api.post(file_url+"/trash?expected=2").raise_for_status()
        api.post(file_url+"/purge?expected=2").raise_for_status()
        assert api.get(file_url+"/versions/1").status_code==404
        assert api.get(raw_url,headers={"Authorization":"Bearer reviewer-key"}).content==doc.getvalue()
        assert not errors,errors
        print(json.dumps({"fixture":True,"viewport":1366,"editor":box,"materials":right,"head":3,"review":"reject","unsaved_protected":True,"phone":"Pixel 7 Chromium emulation"},ensure_ascii=False))
        browser.close()

if __name__=="__main__":
    out=Path(tempfile.mkdtemp(prefix="edit-chromium-",dir=HERE))
    os.environ["GOV_SCENARIO_RUN_ROOT"]=str(out/"runtime")
    with closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
    app,rt,_=build_app(port=port,engine_kind="fixture")
    server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,log_level="warning"))
    t=threading.Thread(target=server.run,daemon=True);t.start()
    try:
        for _ in range(100):
            if server.started:break
            time.sleep(.05)
        check(f"http://127.0.0.1:{port}",out)
    finally:
        server.should_exit=True;t.join(5);rt.close()
