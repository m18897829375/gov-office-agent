# -*- coding: utf-8 -*-
"""临时探测脚本：抓页面并打印状态/链接，用于发现新站点问答栏目。"""
import re
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "zh-CN,zh;q=0.9"}


def g(u: str):
    r = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=25)
    b = r.read()
    for enc in ("utf-8", "gb18030"):
        try:
            t = b.decode(enc)
            if t.count("\ufffd") < 5:
                return r.status, t
        except Exception:  # noqa: BLE001
            pass
    return r.status, b.decode("gb18030", "ignore")


LINK = re.compile(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", re.S | re.I)


def probe(u: str, show: int = 40, pat: str = ""):
    try:
        st, t = g(u)
    except Exception as exc:  # noqa: BLE001
        print(f"[ERR] {u} {exc!r}")
        return None
    print(f"[{st}] {u}  len={len(t)}")
    txt = re.sub(r"(?is)<(script|style).*?</\1>", "", t)
    txt = re.sub(r"(?s)<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    print("   TEXT:", txt[:300])
    n = 0
    for h, x in LINK.findall(t):
        x = re.sub(r"<[^>]+>", "", x).strip()
        x = re.sub(r"\s+", " ", x)
        if pat and not re.search(pat, h):
            continue
        print(f"   {h} | {x[:60]}")
        n += 1
        if n >= show:
            break
    return t


if __name__ == "__main__":
    for u in sys.argv[1:]:
        probe(u)
        print("-" * 70)
