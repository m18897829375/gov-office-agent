# -*- coding: utf-8 -*-
"""通用抓取/清洗工具（S1 采集脚本共用）。"""
import hashlib
import html
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "s1"
CACHE.mkdir(parents=True, exist_ok=True)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
      "Accept-Language": "zh-CN,zh;q=0.9"}

LAST: dict[str, float] = {}
MIN_GAP = 0.6  # 单站间隔 >= 0.5s


def _throttle(host: str) -> None:
    now = time.time()
    prev = LAST.get(host, 0.0)
    if prev and now - prev < MIN_GAP:
        time.sleep(MIN_GAP - (now - prev))
    LAST[host] = time.time()


def fetch(url: str, binary: bool = False, refresh: bool = False, timeout: int = 30):
    """带磁盘缓存的 GET。返回 (text|bytes, status)。"""
    key = hashlib.sha1(url.encode()).hexdigest()[:20]
    ext = ".bin" if binary else ".html"
    p = CACHE / (key + ext)
    meta = CACHE / (key + ".meta")
    if p.exists() and not refresh:
        return (p.read_bytes() if binary else p.read_text("utf-8", "ignore")), _read_status(meta)
    host = re.sub(r"^https?://([^/]+).*$", r"\1", url)
    _throttle(host)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        blob = r.read()
        status = r.status
        enc = _sniff_enc(r.headers.get("Content-Type", ""), blob)
    if binary:
        p.write_bytes(blob)
        meta.write_text(str(status), encoding="utf-8")
        return blob, status
    txt = _decode(blob, enc)
    p.write_text(txt, encoding="utf-8")
    meta.write_text(str(status), encoding="utf-8")
    return txt, status


def _read_status(meta: Path) -> int:
    try:
        return int(meta.read_text("utf-8").strip())
    except Exception:  # noqa: BLE001
        return 0


def _sniff_enc(ct: str, blob: bytes) -> str:
    m = re.search(r"charset=[\"']?([\w-]+)", ct, re.I)
    if m:
        return m.group(1).lower()
    m2 = re.search(rb"charset=[\"']?([\w-]+)", blob[:4000], re.I)
    if m2:
        return m2.group(1).decode("ascii", "ignore").lower()
    return "utf-8"


def _decode(blob: bytes, enc: str) -> str:
    for cand in (enc, "utf-8", "gb18030"):
        try:
            txt = blob.decode(cand, "ignore")
        except LookupError:
            continue
        if txt.count("\ufffd") <= max(3, len(txt) // 2000):
            return txt
    return blob.decode("gb18030", "ignore")


TAG_BREAK = re.compile(r"(?i)</(p|div|li|h[1-6]|tr|td|dd|dt|section|article)>|<br\s*/?>|</tr>")


def body_text(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style|noscript|iframe).*?</\1>", "", raw)
    t = re.sub(r"(?is)<!--.*?-->", "", t)
    t = TAG_BREAK.sub("\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ").replace("\u3000", " ")
    lines = [ln.strip() for ln in t.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def norm_space(s: str) -> str:
    return re.sub(r"\s+", "", s)


def links(raw: str, base: str = "") -> list[tuple[str, str]]:
    from urllib.parse import urljoin
    out = []
    for h, txt in re.findall(r"<a[^>]+href=[\"']([^\"']+)[\"'][^>]*>(.*?)</a>", raw, re.S | re.I):
        t = html.unescape(re.sub(r"<[^>]+>", "", txt)).strip()
        t = re.sub(r"\s+", " ", t)
        out.append((urljoin(base, h) if base else h, t))
    return out
