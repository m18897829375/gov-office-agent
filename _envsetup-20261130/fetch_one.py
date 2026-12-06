#!/usr/bin/env python3
"""fetch_one.py - fetch ONE repo file with a segmented ranged GET, writing to <name>.part
then renaming on success. Safe to run several instances concurrently for different files.

Used because single-process/24-thread throughput on this container plateaus around
5 MB/s (per-connection throttle), while shards are independent files.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

API = "https://www.modelscope.cn/api/v1/models/{repo}/repo/files?Revision=master&Root="
RESOLVE = "https://www.modelscope.cn/models/{repo}/resolve/master/{path}"


def sizes(repo):
    r = requests.get(API.format(repo=repo), timeout=40)
    r.raise_for_status()
    return {f["Path"]: int(f["Size"]) for f in (r.json().get("Data") or {}).get("Files") or []}


def fetch_seg(url, fd, off, size, retries=99):
    end = off + size - 1
    for attempt in range(retries):
        try:
            r = requests.get(url, headers={"Range": "bytes=%d-%d" % (off, end)},
                             timeout=(20, 240), stream=True)
            if r.status_code not in (206, 200):
                raise RuntimeError("HTTP %d" % r.status_code)
            data = b"".join(r.iter_content(1 << 20))
            if len(data) != size:
                raise RuntimeError("short read %d/%d" % (len(data), size))
            os.pwrite(fd, data, off)
            return size
        except Exception:
            if attempt == retries - 1:
                raise
            time.sleep(min(30, 1 + attempt * 2))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="cyankiwi/Qwen3-30B-A3B-Instruct-2507-AWQ-4bit")
    ap.add_argument("--dest", default="/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ")
    ap.add_argument("--name", required=True)
    ap.add_argument("--workers", type=int, default=16)
    ap.add_argument("--seg-mb", type=int, default=16)
    args = ap.parse_args()

    total = sizes(args.repo)[args.name]
    final = os.path.join(args.dest, args.name)
    part = final + ".part"
    if os.path.exists(final) and os.path.getsize(final) == total:
        print("%s: already complete" % args.name, flush=True)
        return 0
    if os.path.exists(part) and os.path.getsize(part) == total:
        os.replace(part, final)
        print("%s: part complete -> renamed" % args.name, flush=True)
        return 0

    seg = args.seg_mb * 1024 * 1024
    url = RESOLVE.format(repo=args.repo, path=args.name)
    fd = os.open(part, os.O_RDWR | os.O_CREAT, 0o644)
    os.ftruncate(fd, total)
    segs = [(o, min(seg, total - o)) for o in range(0, total, seg)]
    done = 0
    t0 = time.time()
    print("%s: %d bytes, %d segs, %d workers" % (args.name, total, len(segs), args.workers), flush=True)
    try:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(fetch_seg, url, fd, o, s) for o, s in segs]
            for f in as_completed(futs):
                done += f.result()
                el = max(1.0, time.time() - t0)
                print("%s: %5.1f%% %.2f MB/s eta=%.1f min"
                      % (args.name, done / total * 100, done / el / 1048576,
                         (total - done) / max(1.0, done / el) / 60), flush=True)
    finally:
        os.close(fd)
    got = os.path.getsize(part)
    if got == total:
        os.replace(part, final)
        print("%s: OK %d bytes" % (args.name, got), flush=True)
        return 0
    print("%s: MISMATCH %d != %d" % (args.name, got, total), flush=True)
    return 1


if __name__ == "__main__":
    sys.exit(main())
