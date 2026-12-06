# -*- coding: utf-8 -*-
"""探针 3：完整 item 字段 + 正文页结构。"""
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "s2"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def get(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        return r.status, r.read().decode("utf-8", "ignore")


API = ("https://sousuo.www.gov.cn/search-gov/data?t={t}&q={q}&timetype=timeqb"
       "&sort=pubtime&sortType=1&p=1&n=50&type=gwyzcwjk")

for t in ("zhengcelibrary_gw", "zhengcelibrary_bm"):
    st, raw = get(API.format(t=t, q=""))
    d = json.loads(raw)
    lv = d["searchVO"]["listVO"]
    print("=" * 78)
    print(t, "status", st, "totalCount", d["searchVO"]["totalCount"], "n", len(lv))
    print("FULL item[0]:")
    print(json.dumps(lv[0], ensure_ascii=False, indent=2))
    print("\n--- first 15 titles ---")
    for it in lv[:15]:
        print("  ", it.get("pubtimeStr"), "|", (it.get("pcode") or "-")[:22], "|",
              (it.get("title") or "")[:46], "|ct=", it.get("childtype"), "|org=", (it.get("puborg") or "")[:20])
    time.sleep(0.6)

# 正文页结构
st, raw = get(API.format(t="zhengcelibrary_gw", q=""))
lv = json.loads(raw)["searchVO"]["listVO"]
target = None
for it in lv:
    u = it.get("url") or ""
    if u.startswith("http") and "content" in u:
        target = it
        break
print("\n" + "=" * 78)
print("probe article:", target.get("title") if target else None)
if target:
    st, page = get(target["url"])
    print("status", st, "bytes", len(page))
    (CACHE / "probe_article.html").write_text(page, encoding="utf-8")
    for pat in ["pages_content", "article", "TRS_Editor", "content", "UCAP-CONTENT"]:
        print(f'  contains id/class {pat!r}: ', pat in page)
    m = re.search(r'id="UCAP-CONTENT"[^>]*>(.{0,600})', page, re.S)
    if m:
        print("  UCAP-CONTENT head:", re.sub(r"<[^>]+>", "", m.group(1))[:300])
