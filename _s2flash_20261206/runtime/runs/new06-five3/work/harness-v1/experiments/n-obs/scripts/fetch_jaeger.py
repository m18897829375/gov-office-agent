#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""T25：通过 gh-proxy 多段并发下载 Jaeger windows 版（GitHub 直连慢）。

用法：python fetch_jaeger.py --url <browser_download_url> --out evidence\bin\jaeger.tar.gz
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import os
import time
import urllib.request

MIRRORS = [
    "https://gh-proxy.com/",
    "https://ghproxy.net/",
]


def head_size(url: str) -> int:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "t25"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return int(r.headers["Content-Length"])


def fetch_range(url: str, start: int, end: int, retries: int = 4) -> bytes:
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "t25", "Range": f"bytes={start}-{end}"})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = r.read()
            if len(data) == end - start + 1:
                return data
        except Exception:
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"range {start}-{end} failed")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--parts", type=int, default=8)
    ap.add_argument("--timeout", type=int, default=300)
    args = ap.parse_args()

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    deadline = time.time() + args.timeout

    size = None
    used = None
    for m in MIRRORS:
        try:
            size = head_size(m + args.url)
            used = m
            print(f"[fetch] mirror={m} size={size}")
            break
        except Exception as exc:
            print(f"[fetch] mirror {m} head failed: {exc}")
    if size is None:
        print("[fetch] FAILED: no mirror reachable")
        return 2

    step = size // args.parts + 1
    ranges = [(i * step, min(size - 1, (i + 1) * step - 1)) for i in range(args.parts)]
    t0 = time.time()
    with cf.ThreadPoolExecutor(max_workers=args.parts) as ex:
        futs = [ex.submit(fetch_range, used + args.url, a, b) for a, b in ranges]
        chunks = [f.result() for f in futs]
    if time.time() > deadline:
        print("[fetch] timeout exceeded; partial result discarded")
    blob = b"".join(chunks)
    if len(blob) != size:
        print(f"[fetch] FAILED size mismatch {len(blob)} != {size}")
        return 3
    with open(args.out, "wb") as fh:
        fh.write(blob)
    print(f"[fetch] ok bytes={len(blob)} elapsed_s={round(time.time() - t0, 1)} mirror={used}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
