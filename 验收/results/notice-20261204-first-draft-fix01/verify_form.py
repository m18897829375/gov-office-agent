"""Exercise the actual workbench creation form using synthetic sources, capture POST only."""
import json
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parent
WEB = OUT.parents[2] / "harness-v1/web"
post_bodies = []
sample = {"doc_type": "通知", "elements": {"issuing_agency": "样例县文化局", "main_recipient": "各服务处",
          "subject": "核对资料", "basis": ["清单甲", "《清单乙》第一条"], "copy_to": ["档案室", "办公室"],
          "deadline": "2026年12月15日前", "contact": {"name": "联络岗", "phone": "1234"}},
          "references": [{"doc_id": "materials-" + str(i), "title": "清单" + str(i),
                          "text": " 第一段。\n第二段。 "} for i in range(1, 4)]}
def mock_api(route):
    path = route.request.url.split("/v1/scenarios/")[-1]
    if route.request.method == "POST":
        post_bodies.append(route.request.post_data_json)
        route.fulfill(status=422, json={"detail": "表单测试在请求边界终止"})
    elif path == "meta":
        route.fulfill(json={"me":{"user_id":"test","roles":["clerk"]},"engine":{"mock":False}})
    elif path == "samples/S2":
        route.fulfill(json={"input": sample})
    else:
        route.fulfill(json={"items":[]})

def run():
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(WEB)))
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page()
            page.route("**/v1/scenarios/**", mock_api)
            page.goto(f"http://127.0.0.1:{server.server_port}/index.html")
            page.select_option("#scenario-select","S2")
            page.click("#load-sample")
            page.wait_for_function("document.querySelectorAll('[data-reference-row]').length === 3")
            assert page.locator("#add-reference").is_disabled()
            page.click("#create-submit")
            page.wait_for_timeout(160)
            assert post_bodies[-1]["input"] == sample and post_bodies[-1]["submit"]
            page.select_option("#scenario-select", "S3")
            page.select_option("#scenario-select", "S2")
            for k in ["issuing_agency","main_recipient","subject"]:
                page.fill("#"+k,sample["elements"][k])
            page.fill("#ref_title","单篇材料")
            page.fill("#ref_text","两个段落\n原文")
            page.click("#create-draft")
            page.wait_for_timeout(150)
            assert post_bodies[-1]["input"]["references"] == [{"doc_id":"ref-001","title":"单篇材料","text":"两个段落\n原文"}]
            page.click("#add-reference")
            page.fill("#ref_doc_id_2","custom-file")
            page.fill("#ref_title_2","第二篇")
            page.click("#create-draft")
            assert len(post_bodies) == 2
            page.fill("#ref_text_2","第二篇正文。")
            page.click("#create-draft")
            page.wait_for_timeout(150)
            assert post_bodies[-1]["input"]["references"][1] == {"doc_id":"custom-file","title":"第二篇","text":"第二篇正文。"}
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
    (OUT/"browser-evidence.json").write_text(json.dumps({"three_refs_preserved":True,"single_default_id":True,
        "partial_reference_blocked":True,"manual_second_ref_preserved":True,"payloads":post_bodies}, ensure_ascii=False,indent=2), encoding="utf8")

if __name__ == "__main__":
    run()
