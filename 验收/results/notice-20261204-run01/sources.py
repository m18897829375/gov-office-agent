"""Keep source bytes and the publicly visible passages alongside the submitted summaries."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import json
from bs4 import BeautifulSoup
import httpx
from replay import OUT, CASES, save
import time
root=OUT/"public-sources"
root.mkdir(exist_ok=True)
urls={}
for p in sorted(CASES.glob("new-*/sources.json")):
    source=json.loads(p.read_text(encoding="utf8"))["sources"][0]
    urls.setdefault(source[1],[]).append(p.parent.name)
def fetch(item):
    url,cases=item
    name=hashlib.sha256(url.encode()).hexdigest()[:12]
    meta={"url":url,"cases":cases,"retrieved_at":time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    try:
        response=httpx.get(url,timeout=15,follow_redirects=True)
        meta["http"]=response.status_code
        response.raise_for_status()
        raw=response.content
        (root/(name+".html")).write_bytes(raw)
        soup=BeautifulSoup(raw,"html.parser",from_encoding="utf-8")
        for node in soup(["script","style"]): node.decompose()
        lines=[t.strip() for t in soup.stripped_strings]
        excerpts=[t for t in lines if any(k in t for k in ["临时挂失","资格认证","养老保险关系","卡面","应用状态","个人社保权益","失业保险待遇申领"])]
        meta.update(sha256=hashlib.sha256(raw).hexdigest(),title=soup.title.get_text(strip=True) if soup.title else "",passages=excerpts,verified_text=bool(excerpts))
    except Exception as exc:
        meta["error"]=str(exc)
    save(root/(name+".json"),meta)
    print(cases,meta.get("http"),len(meta.get("passages",[])),flush=True)
with ThreadPoolExecutor(max_workers=5) as pool:list(pool.map(fetch,urls.items()))
cache=OUT.parents[2]/"s3-eval/_cache/s2"
materials=json.loads((cache/"s2_materials.json").read_text(encoding="utf8"))
for p in CASES.glob("s2-real-*/sources.json"):
    sources=materials.get(p.parent.name,[])
    manifest=[]
    for s in sources:
        url=s["url"]
        sha=hashlib.sha1(url.encode()).hexdigest()[:20]
        html=cache/(sha+".html")
        manifest.append({**s,"source_map":str(cache/"s2_materials.json"),"cached_html":str(html) if html.exists() else None})
    save(p.parent/"reference-links.json",manifest)

