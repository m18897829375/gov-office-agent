#!/usr/bin/env python3
"""Parallel segmented ModelScope downloader for Qwen3-30B-A3B-Instruct-2507-AWQ-4bit.

Reused verbatim from runs/b-moe-20261117/d3_stage3_msfetch.sh (the recipe that
produced the running baseline on westd:49983 / westd:31621).  Hub is unreachable
from AutoDL containers; ModelScope is the only source (E99/E100/E125/E182).

Resumable: files whose on-disk size already equals the repo size are skipped;
big shards are re-downloaded per 32 MiB segment with 8 retries each.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

SEG = 32 * 1024 * 1024
WORKERS = 24
API = "https://www.modelscope.cn/api/v1/models/{repo}/repo/files?Revision=master&Root="
RESOLVE = "https://www.modelscope.cn/models/{repo}/resolve/master/{path}"


def file_list(repo):
    r = requests.get(API.format(repo=repo), timeout=40)
    r.raise_for_status()
    data = (r.json().get("Data") or {}).get("Files") or []
    return [(f["Path"], int(f["Size"])) for f in data]


def fetch_small(repo, dest, name, total):
    path = os.path.join(dest, name)
    if os.path.exists(path) and os.path.getsize(path) == total:
        return "%s: skip (complete)" % name
    os.makedirs(os.path.dirname(path) or dest, exist_ok=True)
    r = requests.get(RESOLVE.format(repo=repo, path=name), timeout=120, stream=True)
    r.raise_for_status()
    with open(path, "wb") as f:
        for chunk in r.iter_content(1 << 20):
            f.write(chunk)
    return "%s: %d" % (name, os.path.getsize(path))


def fetch_seg(url, fd, off, size, retries=8):
    end = off + size - 1
    for attempt in range(retries):
        try:
            r = requests.get(url, headers={"Range": "bytes=%d-%d" % (off, end)},
                             timeout=(20, 180), stream=True)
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
            time.sleep(min(30, 2 + attempt * 3))


def fetch_big(repo, dest, name, total):
    path = os.path.join(dest, name)
    if os.path.exists(path) and os.path.getsize(path) == total:
        print("%s: already complete" % name, flush=True)
        return
    url = RESOLVE.format(repo=repo, path=name)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
    os.ftruncate(fd, total)
    segs = [(o, min(SEG, total - o)) for o in range(0, total, SEG)]
    done = 0
    t0 = time.time()
    try:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            futures = [pool.submit(fetch_seg, url, fd, o, s) for o, s in segs]
            for fut in as_completed(futures):
                done += fut.result()
                elapsed = max(1.0, time.time() - t0)
                print("%s: %5.1f%%  %.2f MB/s  eta=%.1f min"
                      % (name, done / total * 100, done / elapsed / 1048576,
                         (total - done) / max(1.0, done / elapsed) / 60), flush=True)
    finally:
        os.close(fd)
    got = os.path.getsize(path)
    print("%s: verify %d == %d %s" % (name, got, total, "OK" if got == total else "MISMATCH"),
          flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default="cyankiwi/Qwen3-30B-A3B-Instruct-2507-AWQ-4bit")
    ap.add_argument("--dest", default="/root/autodl-tmp/models/Qwen3-30B-A3B-2507-AWQ")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args()

    files = file_list(args.repo)
    total = sum(s for _, s in files)
    print("repo=%s\ndest=%s\nfiles=%d total=%d (%.2f GB)"
          % (args.repo, args.dest, len(files), total, total / 1e9), flush=True)
    if args.list:
        for p, s in sorted(files, key=lambda x: -x[1]):
            print("  %13d  %s" % (s, p))
        return 0

    os.makedirs(args.dest, exist_ok=True)
    small = [(p, s) for p, s in files if s < SEG]
    big = sorted([(p, s) for p, s in files if s >= SEG], key=lambda x: -x[1])
    print("\nsmall files (%d)..." % len(small), flush=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        for msg in pool.map(lambda x: fetch_small(args.repo, args.dest, x[0], x[1]), small):
            print("  " + msg, flush=True)

    for p, s in big:
        print("\nbig file: %s  %.2f GB" % (p, s / 1e9), flush=True)
        fetch_big(args.repo, args.dest, p, s)

    print("\nALL_DONE", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
