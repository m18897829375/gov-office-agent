# -*- coding: utf-8 -*-
"""探针 12：search.gd.gov.cn/jsonp 能否按关键词检索 gkmlpt 公文。"""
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
CACHE = DIR / "_cache" / "s2" / "ext"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}


def get(url):
    key = hashlib.sha1(url.encode()).hexdigest()[:16] + ".html"
    p = CACHE / key
    if p.exists():
        return p.read_text("utf-8", errors="ignore")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        blob = r.read()
    p.write_bytes(blob)
    time.sleep(0.6)
    for enc in ("utf-8", "gb18030"):
        try:
            return blob.decode(enc)
        except Exception:  # noqa: BLE001
            continue
    return blob.decode("utf-8", "ignore")


BASE = "https://search.gd.gov.cn/jsonp"
tries = [
    {"siteCode": "663239", "keyword": "请示", "page": 1, "pageSize": 20},
    {"siteid": "663239", "q": "请示", "page": 1, "pagesize": 20},
    {"siteCode": "663239", "q": "请示", "page": 1, "pageSize": 20, "jsoncallback": "cb"},
    {"q": "关于的请示", "page": 1, "pageSize": 20, "sort": "time"},
]
for params in tries:
    url = BASE + "?" + urllib.parse.urlencode(params)
    try:
        raw = get(url)
    except Exception as exc:  # noqa: BLE001
        print("[ERR]", url[:110], repr(exc)[:130])
        continue
    print("\n" + "=" * 70)
    print(url[:130])
    print("bytes", len(raw), "head:", raw[:320].replace("\n", " "))
    print("  post_ 链接数:", len(re.findall(r"post_\d+\.html", raw)))
