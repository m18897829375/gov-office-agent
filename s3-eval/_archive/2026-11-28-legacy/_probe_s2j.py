# -*- coding: utf-8 -*-
"""探针 10：gkmlpt 目录页能否枚举条目（请示/报告 的可扩展来源）。"""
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


CANDS = [
    "http://www.puning.gov.cn/jypndpnc/gkmlpt/index",
    "http://www.jiedong.gov.cn/jysjdqglzrmzf/gkmlpt/index",
]
for u in CANDS:
    try:
        raw = get(u)
    except Exception as exc:  # noqa: BLE001
        print("[ERR]", u, repr(exc)[:120])
        continue
    posts = re.findall(r'href="([^"]*post_\d+\.html)"[^>]*>(.*?)</a>', raw, re.S)
    print("\n" + "=" * 70)
    print(u, "bytes", len(raw), "条目", len(posts))
    # 也看有没有 json/api
    for m in set(re.findall(r'(/gkmlpt/[a-z/]*api[a-z/]*)', raw)):
        print("  api hint:", m)
    for href, t in posts[:20]:
        tt = html.unescape(re.sub(r"<[^>]+>", "", t)).strip()
        print("   ", href[-42:], "|", tt[:52])
