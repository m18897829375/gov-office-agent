# -*- coding: utf-8 -*-
"""探针 7：q= 定向检索（URL 编码）+ 看标题是否含请请示/报告文种。"""
import hashlib
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "s2"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def get(url):
    key = hashlib.sha1(url.encode()).hexdigest()[:16] + ".html"
    p = CACHE / key
    if p.exists():
        return p.read_text("utf-8", errors="ignore")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=45) as r:
        blob = r.read()
    p.write_bytes(blob)
    time.sleep(0.55)
    return blob.decode("utf-8", "ignore")


def q(t, query="", p=1, n=50):
    url = (f"https://sousuo.www.gov.cn/search-gov/data?t={t}&q={urllib.parse.quote(query)}"
           f"&timetype=timeqb&sort=pubtime&sortType=1&p={p}&n={n}&type=gwyzcwjk")
    try:
        return json.loads(get(url)), None
    except Exception as exc:  # noqa: BLE001
        return None, repr(exc)[:150]


for t in ("zhengcelibrary_gw", "zhengcelibrary_bm"):
    for kw in ("请示", "报告"):
        allhit, titles = [], 0
        for p in range(1, 5):
            d, err = q(t, kw, p=p)
            if err:
                print("  ERR", t, kw, p, err)
                break
            sv = d.get("searchVO") or {}
            lv = sv.get("listVO") or []
            if p == 1:
                print(f"\n{t} q={kw}: total={sv.get('totalCount')}")
            for it in lv:
                titles += 1
                ti = it.get("title") or ""
                if re.search(r"(的请示|的函|的报告|请示|报告)", ti):
                    allhit.append(it)
        print(f"  扫描 {titles} 条，标题含请示/报告 {len(allhit)} 条")
        for it in allhit[:14]:
            print("    ", it.get("pubtimeStr"), "|", (it.get("pcode") or "-")[:20], "|", (it.get("title") or "")[:58])
