from observe import BASE, ROOT, TASKS, fill_form, save
from playwright.sync_api import sync_playwright
data={"doc_type":"通知","elements":{"subject":"测试字段序列化","main_recipient":"表单检验组","issuing_agency":"表单检验办公室","basis":["参考 甲","参考乙"],"deadline":"2030年6月1日","contact":{"name":"测试岗","phone":"内线101"}},"references":[{"doc_id":"模拟-A","title":"参考 甲","text":"首行。\n次行保留两个  空格。"},{"doc_id":"模拟-B","title":"参考乙","text":"第二篇独立文本。"}]}
with sync_playwright() as pw:
    browser=pw.chromium.launch()
    page=browser.new_page()
    page.goto(BASE+"/#key=clerk-key")
    page.select_option("#scenario-select","S2")
    fill_form(page,data)
    captured=[]
    def capture(route):
        captured.append(route.request.post_data_json)
        route.fulfill(status=422,json={"error":{"code":"dryrun","message":"intercepted"}})
    page.route("**"+TASKS,capture)
    page.click("#create-submit")
    page.get_by_text("创建失败",exact=False).wait_for()
    assert captured==[{"scenario":"S2","submit":True,"assemble":True,"input":data}],captured
    save(ROOT/"preflight-form.json",{"input":data,"request":captured[0],"reached_backend":False,"same":True})
    browser.close()
