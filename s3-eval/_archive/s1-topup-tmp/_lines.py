# -*- coding: utf-8 -*-
"""临时：打印页面正文行（去标签），用于分析详情页结构。"""
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
from _probe import g  # noqa: E402


def lines_of(u: str, head: int = 0, tail: int = 0, grep: str = ""):
    st, raw = g(u)
    t = re.sub(r"(?is)<(script|style|noscript|iframe).*?</\1>", "", raw)
    t = re.sub(r"(?is)<!--.*?-->", "", t)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|td|dd|dt|section|article)>|<br\s*/?>|</tr>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    import html as H
    t = H.unescape(t).replace("\u00a0", " ").replace("\u3000", " ")
    ls = [ln.strip() for ln in t.splitlines() if ln.strip()]
    print(f"[{st}] {u}  lines={len(ls)}")
    if grep:
        idx = [i for i, ln in enumerate(ls) if re.search(grep, ln)]
        for i in idx:
            for j in range(max(0, i - 2), min(len(ls), i + 6)):
                print(f"  {j:4d}: {ls[j][:160]}")
            print("  ---")
        return
    for i, ln in enumerate(ls):
        if head and i >= head:
            break
        print(f"  {i:4d}: {ln[:160]}")
    if tail:
        print("  ...")
        for i in range(max(0, len(ls) - tail), len(ls)):
            print(f"  {i:4d}: {ls[i][:160]}")


if __name__ == "__main__":
    a = sys.argv[1:]
    u = a[0]
    kw = dict(head=0, tail=0, grep="")
    if "--head" in a:
        kw["head"] = int(a[a.index("--head") + 1])
    if "--tail" in a:
        kw["tail"] = int(a[a.index("--tail") + 1])
    if "--grep" in a:
        kw["grep"] = a[a.index("--grep") + 1]
    lines_of(u, **kw)
