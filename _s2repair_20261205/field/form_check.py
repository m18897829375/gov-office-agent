"""No network: intercept every browser request and serve frozen HTML/JS and mock replies."""
import asyncio
from urllib.parse import urlsplit
from playwright.async_api import async_playwright
from runner import frozen, HERE, fill_form

async def check():
    _,m=frozen()
    async with async_playwright() as p:
        browser=await p.chromium.launch(channel='msedge',args=['--disable-background-networking'])
        for v in 'ABCD':
            web=HERE.parent/v/'harness-v1/web'
            if not web.exists(): continue
            page=await browser.new_page()
            posts=[]
            async def intercept(route):
                req=route.request
                url=urlsplit(req.url)
                assert url.netloc=='offline.invalid'
                name=url.path.lstrip('/')
                if req.method=='POST':
                    posts.append(req.post_data_json)
                    return await route.fulfill(status=422,json={'error':{'code':'offline-stop','message':'local interception'}})
                if name.startswith('v1/'):
                    body={'engine':{'mock':True},'me':{'user_id':'offline','roles':[]}} if name.endswith('/meta') else {'items':[]}
                    return await route.fulfill(json=body)
                f=web/(name or 'index.html')
                if f.is_file(): return await route.fulfill(path=f)
                await route.abort()
            await page.route('**/*',intercept)
            await page.goto('http://offline.invalid/')
            for k in ('field-01','field-02','field-03','diag-01','diag-02','diag-03','diag-04'):
                await fill_form(page,m[k])
                async with page.expect_response(lambda r:r.request.method=='POST'):
                    await page.click('#create-submit')
                assert posts[-1]==dict(scenario='S2',input=m[k]['input'],submit=True,assemble=True),k
            print(v,len(posts),'real form POSTs intercepted locally')
            await page.close()
        await browser.close()
if __name__=='__main__': asyncio.run(check())
