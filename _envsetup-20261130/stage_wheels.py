#!/usr/bin/env python3
"""stage_wheels.py - put the exact wheel set for the pinned stack on local disk *without*
touching the env and without using pip/uv's single-connection downloader.

Wheel identities are read from uv's own resolution cache
(/root/.cache/uv/wheels-v8/index/<index>/<pkg>/<version>-<tags>/metadata.msgpack), so the
versions are exactly the ones the resolver already picked. URLs are then resolved from the
matching simple index page and every wheel is fetched with concurrent ranged GETs.

Result: `pip install --no-index --find-links /root/autodl-tmp/wheels <specs>`.
"""
from __future__ import annotations

import os
import re
import sys
import json
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

CACHE = "/root/.cache/uv/wheels-v8/index"
DEST = "/root/autodl-tmp/wheels"
ALIYUN = "https://mirrors.aliyun.com/pypi/simple/%s/"
PYTORCH = "https://download.pytorch.org/whl/cu130/%s/"
SEG = 16 * 1024 * 1024
FILE_WORKERS = 10
FILES_IN_FLIGHT = 6


def log(*a):
    print(*a, flush=True)


def wheel_identities():
    """(normalised_pkg, filename) from uv's cache tree."""
    out = []
    for idx in os.listdir(CACHE):
        ipath = os.path.join(CACHE, idx)
        if not os.path.isdir(ipath):
            continue
        for pkg in os.listdir(ipath):
            ppath = os.path.join(ipath, pkg)
            if not os.path.isdir(ppath):
                continue
            for vt in os.listdir(ppath):
                # vt looks like 13.0.88-py3-none-manylinux2010_x86_64.manylinux_2_12_x86_64.msgpack
                if vt.endswith(".msgpack"):
                    vt = vt[: -len(".msgpack")]
                fn = "%s-%s.whl" % (pkg.replace("-", "_"), vt)
                out.append((pkg, fn, idx))
    # de-duplicate, keep the pytorch-index identity for torch itself
    seen = {}
    for pkg, fn, idx in out:
        seen.setdefault(fn, (pkg, idx))
    return [(pkg, fn, idx) for fn, (pkg, idx) in seen.items()]


PYTORCH_IDX = "09e0bc338403d139"   # uv's cache dir for download.pytorch.org/whl/cu130


def resolve_url(pkg, fn, idx):
    base = (PYTORCH % pkg) if idx == PYTORCH_IDX else (ALIYUN % pkg)
    try:
        html = urllib.request.urlopen(base, timeout=60).read().decode("utf-8", "replace")
    except Exception as e:
        log("  index fetch failed %s: %s" % (pkg, e))
        return None
    hrefs = re.findall(r'href="([^"]+)"', html)
    for h in hrefs:
        h = h.split("#")[0]
        name = h.split("/")[-1]
        if name == fn:
            if h.startswith("../"):
                h = ("https://mirrors.aliyun.com/pypi/" + h[3:]) if idx != PYTORCH_IDX else h
            elif h.startswith("/"):
                h = ("https://mirrors.aliyun.com" + h) if idx != PYTORCH_IDX else "https://download.pytorch.org" + h
            elif not h.startswith("http"):
                h = base + h
            return h
    return None


def fetch_seg(url, path, off, size, retries=40):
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
            fd = os.open(path, os.O_RDWR)
            try:
                os.pwrite(fd, data, off)
            finally:
                os.close(fd)
            return size
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(min(15, 1 + attempt))


def get_total(url):
    r = requests.get(url, headers={"Range": "bytes=0-0"}, stream=True, timeout=60)
    cr = r.headers.get("Content-Range")
    r.close()
    if cr and "/" in cr:
        return int(cr.split("/")[-1])
    r = requests.head(url, allow_redirects=True, timeout=60)
    return int(r.headers.get("Content-Length") or 0)


def fetch(fn, url):
    path = os.path.join(DEST, fn)
    if os.path.exists(path) and not path.endswith(".part"):
        log("  cached %s" % fn)
        return path
    total = get_total(url)
    if not total:
        log("  NO_SIZE %s" % fn)
        return None
    part = path + ".part"
    with open(part, "wb") as f:
        f.truncate(total)
    segs = [(o, min(SEG, total - o)) for o in range(0, total, SEG)]
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=FILE_WORKERS) as pool:
        futs = [pool.submit(fetch_seg, url, part, o, s) for o, s in segs]
        for f in as_completed(futs):
            f.result()
    el = max(0.1, time.time() - t0)
    if os.path.getsize(part) == total:
        os.replace(part, path)
        log("  %-64s %6.1f MB  %.1f s" % (fn, total / 1e6, el))
        return path
    log("  MISMATCH %s" % fn)
    return None


def main():
    os.makedirs(DEST, exist_ok=True)
    ids = wheel_identities()
    log("identities from uv cache: %d" % len(ids))
    jobs = []
    for pkg, fn, idx in ids:
        u = resolve_url(pkg, fn, idx)
        if u:
            jobs.append((fn, u))
        else:
            log("  UNRESOLVED %s" % fn)
    log("resolved %d urls" % len(jobs))
    ok = 0
    with ThreadPoolExecutor(max_workers=FILES_IN_FLIGHT) as pool:
        futs = {pool.submit(fetch, fn, u): fn for fn, u in jobs}
        for f in as_completed(futs):
            if f.result():
                ok += 1
    tot = sum(os.path.getsize(os.path.join(DEST, f)) for f in os.listdir(DEST) if f.endswith(".whl"))
    log("STAGED %d/%d wheels, %.2f GB in %s" % (ok, len(jobs), tot / 1e9, DEST))
    log("STAGE_DONE")
    return 0 if ok == len(jobs) else 3


if __name__ == "__main__":
    sys.exit(main())
