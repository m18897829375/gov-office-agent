# -*- coding: utf-8 -*-
"""探针 5：全库文种分布摸底 + 正文尾部结构（主送/落款）检查。"""
import hashlib
import html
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

API = ("https://sousuo.www.gov.cn/search-gov/data?t={t}&q=&timetype=timeqb"
       "&sort=pubtime&sortType=1&p={p}&n=50&type=gwyzcwjk")


def get(url, binary=False):
    key = hashlib.sha1(url.encode()).hexdigest()[:16] + (".bin" if binary else ".html")
    p = CACHE / key
    if p.exists():
        return p.read_bytes() if binary else p.read_text("utf-8", errors="ignore")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=45) as r:
        blob = r.read()
    p.write_bytes(blob)
    time.sleep(0.55)
    return blob if binary else blob.decode("utf-8", "ignore")


TYPES = [
    ("通知", re.compile(r"的通知$")),
    ("意见", re.compile(r"的意见$")),
    ("批复", re.compile(r"的批复$")),
    ("函", re.compile(r"的函$|^[^，。]{0,40}函$")),
    ("报告", re.compile(r"的报告$")),
    ("请示", re.compile(r"的请示$")),
]

print("[1] 扫描全库标题 ...")
buckets = {k: [] for k, _ in TYPES}
seen = set()
for t in ("zhengcelibrary_gw", "zhengcelibrary_bm"):
    for p in range(1, 41 if t.endswith("bm") else 26):
        try:
            d = json.loads(get(API.format(t=t, p=p)))
        except Exception as exc:  # noqa: BLE001
            print("  [ERR]", t, p, repr(exc)[:120])
            break
        lv = (d.get("searchVO") or {}).get("listVO") or []
        if not lv:
            print("  empty at", t, p)
            break
        for it in lv:
            u = it.get("url") or ""
            if u in seen or not u.startswith("http"):
                continue
            seen.add(u)
            ti = (it.get("title") or "").strip()
            for name, rx in TYPES:
                if rx.search(ti):
                    buckets[name].append(it)
                    break
        if p % 10 == 0:
            print(f"  {t} p{p} done, total seen {len(seen)}")
print("  scanned", len(seen), {k: len(v) for k, v in buckets.items()})
for k, v in buckets.items():
    print(f"\n== {k} ({len(v)}) ==")
    for it in v[:8]:
        print("   ", it.get("pubtimeStr"), "|", (it.get("pcode") or "-")[:20], "|", (it.get("title") or "")[:52])

# 正文结构
print("\n[2] 正文尾部结构 ...")


def body_from_html(raw):
    m = re.search(r'<div[^>]*id="UCAP-CONTENT"[^>]*>(.*?)(?:</div>\s*</div>|<!--)', raw, re.S)
    if not m:
        m = re.search(r'id="UCAP-CONTENT"[^>]*>(.*)', raw, re.S)
        if not m:
            return ""
        seg = m.group(1)
    else:
        seg = m.group(1)
    seg = re.sub(r"(?is)<(script|style).*?</\1>", "", seg)
    seg = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", seg)
    seg = re.sub(r"(?s)<[^>]+>", "", seg)
    seg = html.unescape(seg).replace("\u00a0", " ")
    lines = [ln.replace("　", " ").strip() for ln in seg.splitlines()]
    return "\n".join(ln for ln in lines if ln)


n = 0
for name in ("通知", "意见", "批复", "函", "报告"):
    for it in buckets[name][:3]:
        raw = get(it["url"])
        txt = body_from_html(raw)
        n += 1
        print(f"\n--- [{name}] {it.get('title')[:44]} len={len(txt)}")
        print("  HEAD:", txt[:90].replace("\n", " / "))
        print("  TAIL:", txt[-160:].replace("\n", " / "))
        if n >= 10:
            break
    if n >= 10:
        break
