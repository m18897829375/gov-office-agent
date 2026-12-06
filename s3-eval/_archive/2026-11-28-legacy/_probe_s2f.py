# -*- coding: utf-8 -*-
"""探针 6：试探不同 t 通道 + q= 定向检索，找「请示 / 报告」文种。"""
import hashlib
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


def q(t, query="", p=1, n=50, extra=""):
    url = (f"https://sousuo.www.gov.cn/search-gov/data?t={t}&q={query}"
           f"&timetype=timeqb&sort=pubtime&sortType=1&p={p}&n={n}&type=gwyzcwjk{extra}")
    try:
        d = json.loads(get(url))
    except Exception as exc:  # noqa: BLE001
        return None, repr(exc)[:150]
    return d, None


# 1) 试不同 t
print("[1] 试不同 t 通道")
for t in ("zhengcelibrary", "zhengcelibrary_all", "zhengcelibrary_bmwj",
          "govall", "govxxgk", "bumenfile", "zhengcelibrary_gw", "zhengcelibrary_bm"):
    d, err = q(t, "")
    if err:
        print(f"  {t:<24} ERR {err}")
        continue
    sv = d.get("searchVO") or {}
    print(f"  {t:<24} code={d.get('code')} total={sv.get('totalCount')} n={len(sv.get('listVO') or [])}")

# 2) q= 定向
print("\n[2] q= 定向检索（找请示/报告）")
for t in ("zhengcelibrary_gw", "zhengcelibrary_bm"):
    for kw in ("请示", "的报告", "情况报告"):
        d, err = q(t, kw)
        if err:
            print(f"  {t} q={kw} ERR {err}")
            continue
        lv = (d.get("searchVO") or {}).get("listVO") or []
        hit = [it for it in lv if re.search(r"(的请示|的报告)", it.get("title") or "")]
        print(f"  {t} q={kw}: total={(d.get('searchVO') or {}).get('totalCount')} "
              f"returned={len(lv)} 标题命中={len(hit)}")
        for it in hit[:6]:
            print("     ", it.get("pubtimeStr"), "|", (it.get("title") or "")[:56])
