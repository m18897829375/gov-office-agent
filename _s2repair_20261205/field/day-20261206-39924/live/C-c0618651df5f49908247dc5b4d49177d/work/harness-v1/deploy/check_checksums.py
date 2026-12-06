#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线包校验和自检（等价 `sha256sum -c`，跨平台可跑）。

    python deploy/check_checksums.py deploy/bundle

逐条读 `checksums*.txt`（LF 写出），对每行 `sha256  <rel>` 重新算哈希并比对，
输出 `ok / bad / missing` 计数；有任何不一致 → 退出码 1（可用于发版闸门）。

为什么不用 `sha256sum -c`：Windows 目标机上没有 coreutils，而构建/发版前的自检
常常在 Windows 侧做；判定口径必须与 Linux 完全一致（都按字节 sha256）。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

DEFAULT_NAMES = ["checksums.txt", "checksums-linux-cp311.txt", "checksums-linux-cp312.txt"]


def check(bundle: Path, names: list[str]) -> int:
    total_bad = 0
    for name in names:
        path = bundle / name
        if not path.is_file():
            print(f"MISSING file: {path}", file=sys.stderr)
            total_bad += 1
            continue
        ok = bad = missing = 0
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            digest, _, rel = line.partition("  ")
            rel = rel.strip().lstrip("*")
            target = bundle.joinpath(*rel.split("/"))
            if not target.is_file():
                missing += 1
                print(f"  MISSING {name}: {rel}", file=sys.stderr)
                continue
            if hashlib.sha256(target.read_bytes()).hexdigest() == digest:
                ok += 1
            else:
                bad += 1
                print(f"  BAD {name}: {rel}", file=sys.stderr)
        total_bad += bad + missing
        print(f"{name}: {ok} ok / {bad} bad / {missing} missing")
    print(f"TOTAL: {'PASS' if total_bad == 0 else 'FAIL'}")
    return 0 if total_bad == 0 else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="离线包 checksums 自检")
    ap.add_argument("bundle", nargs="?", default=str(Path(__file__).resolve().parent / "bundle"))
    ap.add_argument("--names", nargs="*", default=DEFAULT_NAMES)
    args = ap.parse_args(argv)
    return check(Path(args.bundle).resolve(), list(args.names))


if __name__ == "__main__":
    raise SystemExit(main())
