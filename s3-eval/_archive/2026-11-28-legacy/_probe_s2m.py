# -*- coding: utf-8 -*-
"""探针 13：验证候选「请示 / 报告」页面（HTML 类），给出正文与要素判定。"""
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
    "https://jxx.nc.gov.cn/jxxrmzf/cxghyjs1fe/202512/86e2d8773ba848c39c209b9fc17e0711.shtml",
    "http://www.jiedong.gov.cn/jyjdxhzzf/gkmlpt/content/0/957/post_957175.html",
]
for u in URLS:
    try:
        raw = get(u)
    except Exception as exc:  # noqa: BLE001
        print("[ERR]", u, repr(exc)[:130])
        continue
    txt = text_of(raw)
    print("\n" + "=" * 78)
    print(u)
    print("bytes", len(raw), "text", len(txt))
    print(txt[:1600])
