# -*- coding: utf-8 -*-
"""临时：完整打印正文行（长行折成多段显示，不截断）。"""
import sys

sys.stdout.reconfigure(encoding="utf-8")
from _probe import g  # noqa: E402
from s1_util import body_text  # noqa: E402


def dump(u: str, a: int = 0, b: int = 999):
    st, raw = g(u)
    ls = [ln for ln in body_text(raw).splitlines() if ln.strip()]
    print(f"[{st}] {u} lines={len(ls)}")
    for i, ln in enumerate(ls):
        if not (a <= i <= b):
            continue
        if len(ln) <= 300:
            print(f"{i:4d}| {ln}")
        else:
            print(f"{i:4d}| {ln[:300]}")
            for k in range(300, len(ln), 300):
                print(f"    | {ln[k:k+300]}")


if __name__ == "__main__":
    u = sys.argv[1]
    a = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    b = int(sys.argv[3]) if len(sys.argv) > 3 else 999
    dump(u, a, b)
