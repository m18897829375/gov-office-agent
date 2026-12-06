#!/usr/bin/env python3
"""get_wheels.py - resolve the full install set, then fetch every wheel with a
resumable multi-range downloader.

Why: pip's own single-connection download from pypi.nvidia.com stalls mid-wheel on this
container (observed: nvidia-cudnn-cu13 366 MB frozen at 256,901,204 B for >3 min), while
segmented ranged GETs against the same URL sustain ~5 MB/s. So resolve with pip
(--dry-run --report, metadata only), fetch with this script, then let pip install from
the local wheel directory with --no-index.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

PY = "/root/miniconda3/envs/vllm/bin/python"
DEST = "/root/autodl-tmp/wheels"
SEG = 16 * 1024 * 1024
WORKERS = 10
REQS = ["torch==2.13.0+cu130", "vllm==0.31.0", "transformers==5.17.0"]
IDX = ["--index-url", "https://download.pytorch.org/whl/cu130",
       "--extra-index-url", "http://mirrors.aliyun.com/pypi/simple",
       "--trusted-host", "mirrors.aliyun.com",
       "--trusted-host", "download.pytorch.org"]

WHEELS = sys.argv[1] if len(sys.argv) > 1 else DEST


def log(*a):
    print(*a, flush=True)


def resolve():
    rep = "/tmp/pip-report.json"
    cmd = [PY, "-m", "pip", "install", "--dry-run", "--ignore-installed",
           "--report", rep] + REQS + IDX
    log("resolving:", " ".join(cmd))
    r = subprocess.run(cmd, capture_output=True, text=True)
    log("resolve rc=%d" % r.returncode)
    if r.returncode != 0:
        log(r.stdout[-3000:])
        log(r.stderr[-3000:])
        raise SystemExit(2)
    d = json.load(open(rep))
    out = []
    for item in d.get("install", []):
        di = item["download_info"]
        url = di["url"]
        name = url.split("/")[-1].split("#")[0]
        h = (di.get("archive_info") or {}).get("hash") or ""
        out.append((name, url, h))
    return out


def fetch_seg(url, fd, off, size, retries=60):
    end = off + size - 1
    for attempt in range(retries):
        try:
            r = requests.get(url, headers={"Range": "bytes=%d-%d" % (off, end)},
                             timeout=(20, 180), stream=True)
            if r.status_code not in (206, 200):
                raise RuntimeError("HTTP %d" % r.status_code)
            data = b"".join(r.iter_content(1 << 20))
            if len(data) != size:
                raise RuntimeError("short %d/%d" % (len(data), size))
            os.pwrite(fd, data, off)
            return size
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(min(20, 1 + attempt))


def fetch(name, url):
    path = os.path.join(WHEELS, name)
    if os.path.exists(path) and not path.endswith(".part"):
        log("  %-58s cached %d" % (name, os.path.getsize(path)))
        return path
    part = path + ".part"
    # size probe
    r = requests.head(url, allow_redirects=True, timeout=40)
    total = int(r.headers.get("Content-Length") or 0)
    if total == 0:
        r = requests.get(url, stream=True, timeout=40)
        total = int(r.headers.get("Content-Length") or 0)
        r.close()
    if total == 0:
        raise RuntimeError("no Content-Length for " + url)
    fd = os.open(part, os.O_RDWR | os.O_CREAT, 0o644)
    os.ftruncate(fd, total)
    segs = [(o, min(SEG, total - o)) for o in range(0, total, SEG)]
    done = 0
    t0 = time.time()
    try:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futs = [pool.submit(fetch_seg, url, fd, o, s) for o, s in segs]
            for f in as_completed(futs):
                done += f.result()
    finally:
        os.close(fd)
    el = max(1.0, time.time() - t0)
    got = os.path.getsize(part)
    if got == total:
        os.replace(part, path)
        log("  %-58s OK %d bytes  %.2f MB/s" % (name, got, got / el / 1048576))
        return path
    log("  %-58s MISMATCH %d != %d" % (name, got, total))
    return None


def main():
    os.makedirs(WHEELS, exist_ok=True)
    items = resolve()
    log("resolved %d wheels" % len(items))
    tot = 0
    ok = 0
    for name, url, h in items:
        log("fetch %s" % name)
        p = fetch(name, url)
        if p:
            ok += 1
            tot += os.path.getsize(p)
    log("fetched %d/%d wheels, %.2f GB" % (ok, len(items), tot / 1e9))
    log("WHEELS_DONE")
    return 0 if ok == len(items) else 3


if __name__ == "__main__":
    sys.exit(main())
