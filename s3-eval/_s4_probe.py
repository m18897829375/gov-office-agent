# -*- coding: utf-8 -*-
"""S4 抓取探针：原始字节落地 + 编码识别 + 状态码记录。"""
import gzip
import re
import sys
import time
import urllib.request
import zlib
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
CACHE = Path(__file__).resolve().parent / "_cache" / "s4"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}


def fetch(url: str, force: bool = False):
    key = re.sub(r"\W+", "_", url)[-90:]
    p = CACHE / (key + ".bin")
    if p.exists() and not force:
        raw = p.read_bytes()
        return raw, None
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=45) as r:
        raw = r.read()
        status = r.status
        hdr = dict(r.headers)
    if hdr.get("Content-Encoding", "").lower() == "gzip" or raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    p.write_bytes(raw)
    time.sleep(0.6)
    return raw, status


def decode(raw: bytes) -> str:
    for enc in ("utf-8", "gb18030", "gbk"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


if __name__ == "__main__":
    for u in sys.argv[1:]:
        try:
            raw, st = fetch(u)
            t = decode(raw)
            title = re.search(r"(?is)<title>(.*?)</title>", t)
            print(f"{st} {len(raw):>7}B  {u}")
            print("   title:", (title.group(1).strip()[:80] if title else "?"))
        except Exception as exc:  # noqa: BLE001
            print(f"ERR {u} {exc!r}")
