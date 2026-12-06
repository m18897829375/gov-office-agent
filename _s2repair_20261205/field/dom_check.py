"""Exercise the first-paint observer locally using static markup; no server or sockets."""
import asyncio
import json
from pathlib import Path
from playwright.async_api import async_playwright
from runner import OBS

async def check():
    async with async_playwright() as p:
        browser=await p.chromium.launch(channel='msedge',args=['--disable-background-networking'])
        page=await browser.new_page()
        await page.route('**/*',lambda route:route.abort())
        events=[]
        await page.expose_binding('fieldEvent',lambda _,e:events.append(e))
        await page.set_content('<button id="create-submit">提交</button><select id="revision-select"><option>1</option></select><textarea id="manual-content"></textarea><button data-action="submit">提交审核</button>')
        await page.evaluate("window.state={me:{user_id:'local'},task:{created_by:'local',allowed_actions:['revise'],id:'local-fake',current_revision:1,head:{content:'合成草稿',validation:{ok:false}}}}")
        await page.evaluate(OBS)
        await page.click('#create-submit')
        await page.fill('#manual-content','合成草稿')
        await page.wait_for_timeout(100)
        assert [e['kind'] for e in events]==['submit','body','editable'], events
        await page.evaluate("state.task.head.validation.ok=true")
        await page.wait_for_timeout(100)
        assert [e['kind'] for e in events]==['submit','body','editable','ready'], events
        print('offline synthetic DOM only:',[(e['kind'],round(e['ms']-events[0]['ms'],1)) for e in events])
        await browser.close()

if __name__=='__main__': asyncio.run(check())
