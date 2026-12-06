#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""经 api.github.com 下载 release 资产（本机直连 github.com 超时，只有 api 可达）。

用法：python fetch_binaries.py opa openfga
记录：版本 tag、asset 名、大小、sha256、下载时间。
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = HERE / "bin"
ENV = HERE / "env"

REPOS = {
    "opa": "open-policy-agent/opa",
    "openfga": "openfga/openfga",
}
PREFER = {
    "opa": ("opa_windows_amd64", ".exe"),
    "openfga": ("openfga_", "windows_amd64"),
}


def api(url: str, accept: str = "application/vnd.github+json") -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "e-authz", "Accept": accept})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def download(url: str, target: Path, accept: str = "application/octet-stream",
             timeout: int = 600) -> int:
    """分块下载（大二进制经 API 重定向到存储域，单次 read 会超时）。"""
    req = urllib.request.Request(url, headers={"User-Agent": "e-authz", "Accept": accept})
    target.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, target.open("wb") as fh:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
            written += len(chunk)
    return written


def pick_asset(assets: list[dict], key: str) -> dict | None:
    pat, extra = PREFER[key]
    cands = [a for a in assets if a["name"].startswith(pat) and extra in a["name"]]
    for ext in (".exe", ".zip", ".tar.gz"):
        for a in cands:
            if a["name"].endswith(ext):
                return a
    return cands[0] if cands else None


def fetch(key: str) -> dict:
    repo = REPOS[key]
    meta = json.loads(api(f"https://api.github.com/repos/{repo}/releases/latest"))
    tag = meta["tag_name"]
    asset = pick_asset(meta["assets"], key)
    if asset is None:
        return {"key": key, "status": "no_asset", "tag": tag,
                "assets": [a["name"] for a in meta["assets"]][:20]}
    name = asset["name"]
    target = BIN / name
    BIN.mkdir(parents=True, exist_ok=True)
    n = download(asset["url"], target)
    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    return {
        "key": key, "status": "ok", "repo": repo, "tag": tag, "asset": name,
        "bytes": len(data), "sha256": digest, "saved": str(target),
        "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "license": {"opa": "Apache-2.0", "openfga": "Apache-2.0"}[key],
    }


def main(argv: list[str]) -> int:
    keys = argv or list(REPOS)
    out = []
    for k in keys:
        try:
            rec = fetch(k)
        except Exception as exc:  # noqa: BLE001
            rec = {"key": k, "status": "error", "error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(rec, ensure_ascii=False))
        out.append(rec)
    ENV.mkdir(parents=True, exist_ok=True)
    (ENV / "binaries.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
