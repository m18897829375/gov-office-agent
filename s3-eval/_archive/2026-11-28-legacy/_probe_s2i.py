# -*- coding: utf-8 -*-
"""探针 9：验证地方/部门官网「请示」「报告」页面可取正文。"""
import hashlib
import html
import re
import sys
import time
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


def text_of(raw):
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|br)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln)


URLS = [
    "http://www.puning.gov.cn/jypndpnc/gkmlpt/content/0/951/post_951660.html",
    "http://www.abjinchuan.gov.cn/abxxgk/c105330/202508/22d9b133f6124b1ca8f2ea3e8d3eca8a.shtml",
    "http://www.puning.gov.cn/jypndpnc/gkmlpt/content/0/954/post_954683.html",
]
for u in URLS:
    try:
        raw = get(u)
    except Exception as exc:  # noqa: BLE001
        print(f"\n[ERR] {u}\n   {exc!r}")
        continue
    txt = text_of(raw)
    print("\n" + "=" * 78)
    print(u, "bytes", len(raw), "text", len(txt))
    print("--- 正文片段 ---")
    print(txt[:1400])
