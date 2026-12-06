# -*- coding: utf-8 -*-
"""探针 11：找 gkmlpt 目录的 AJAX 数据端点。"""
import hashlib
import re
import sys
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "s2" / "ext"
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
    for enc in ("utf-8", "gb18030"):
        try:
            return blob.decode(enc)
        except Exception:  # noqa: BLE001
            continue
    return blob.decode("utf-8", "ignore")


raw = get("http://www.puning.gov.cn/jypndpnc/gkmlpt/index")
print("bytes", len(raw))
for kw in ["api", "ajax", "\.json", "url:", "load(", "getJSON", "catalog", "columnid", "postList"]:
    for m in re.finditer(kw, raw):
        s = raw[max(0, m.start() - 120): m.start() + 160].replace("\n", " ")
        print(f"\n[{kw}] ...{s}...")
        break
print("\n--- script src 列表 ---")
for m in re.findall(r'<script[^>]+src="([^"]+)"', raw)[:15]:
    print("  ", m)
print("\n--- inline script 片段 ---")
for m in re.finditer(r"<script[^>]*>(.*?)</script>", raw, re.S):
    body = m.group(1).strip()
    if body and len(body) > 60:
        print("\n###", body[:700])
