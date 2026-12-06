# -*- coding: utf-8 -*-
"""把本地可跑的中文 reranker 下到 _cache/rerank-e193/models/。

HF 主站（huggingface.co）本机不可达；hf-mirror 匿名配额被打满（429）；
故默认走 **ModelScope 直链**（www.modelscope.cn/models/<repo>/resolve/master/<file>）。

    python _wp3_e194/fetch_reranker.py            # 下载 BAAI/bge-reranker-base
    python _wp3_e194/fetch_reranker.py --check    # 只检查本地是否已就绪（离线）

只写 _cache/rerank-e193/，不碰 _cache/s1kb/ 与任何历史产物。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
ROOT = S3 / "_cache" / "rerank-e193" / "models"
REPO = "BAAI/bge-reranker-base"
MS_BASE = "https://www.modelscope.cn/models/{repo}/resolve/master/{name}"
FILES = [
    "config.json",
    "sentencepiece.bpe.model",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "model.safetensors",
]
REQUIRED = ("config.json", "tokenizer.json", "model.safetensors")


def local_dir() -> Path:
    return ROOT / REPO.split("/")[-1]


def check() -> bool:
    d = local_dir()
    if not d.exists():
        print(f"[check] 缺失目录 {d}", flush=True)
        return False
    missing = [f for f in REQUIRED if not (d / f).exists()]
    if missing:
        print(f"[check] 缺文件 {missing} @ {d}", flush=True)
        return False
    size = sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
    print(f"[check] OK {d} files={sum(1 for p in d.rglob('*') if p.is_file())} "
          f"bytes={size}", flush=True)
    return True


def download_one(repo: str, name: str, dst: Path) -> None:
    url = MS_BASE.format(repo=repo, name=name)
    tmp = dst.with_suffix(dst.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": "wp3/1.0"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=60) as r, tmp.open("wb") as fh:
        total = int(r.headers.get("Content-Length") or 0)
        got = 0
        while True:
            buf = r.read(1 << 20)
            if not buf:
                break
            fh.write(buf)
            got += len(buf)
            if total and got % (64 << 20) < (1 << 20):
                print(f"    {name}: {got / 1e6:.0f}/{total / 1e6:.0f} MB "
                      f"({time.time() - t0:.0f}s)", flush=True)
    tmp.replace(dst)
    print(f"[fetch] {name} -> {dst.stat().st_size / 1e6:.1f} MB "
          f"{time.time() - t0:.1f}s", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--repo", default=REPO)
    ap.add_argument("--files", default="", help="逗号分隔，覆盖默认文件清单")
    args = ap.parse_args()
    if args.check:
        return 0 if check() else 1

    d = local_dir()
    d.mkdir(parents=True, exist_ok=True)
    files = [f for f in (args.files.split(",") if args.files else FILES) if f]
    for name in files:
        dst = d / name
        if dst.exists() and dst.stat().st_size > 0:
            print(f"[skip] {name} 已存在 {dst.stat().st_size / 1e6:.1f} MB", flush=True)
            continue
        download_one(args.repo, name, dst)
    (d / "_source.json").write_text(json.dumps({
        "repo": args.repo, "source": "modelscope", "url_template": MS_BASE,
        "files": files, "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S+08:00"),
        "note": "huggingface.co 不可达、hf-mirror 匿名配额 429，故走 ModelScope 直链落地为本地目录"
    }, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0 if check() else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
