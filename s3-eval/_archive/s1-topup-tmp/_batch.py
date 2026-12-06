# -*- coding: utf-8 -*-
"""临时批量探测：给一批 URL，打印状态/长度/是否含问答标记。"""
import re
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")
from _probe import g  # noqa: E402

urls = [ln.strip() for ln in open(sys.argv[1], encoding="utf-8") if ln.strip() and not ln.startswith("#")]
for u in urls:
    try:
        st, t = g(u)
    except Exception as exc:  # noqa: BLE001
        print(f"[ERR ] {u}  {repr(exc)[:70]}")
        time.sleep(0.5)
        continue
    txt = re.sub(r"(?is)<(script|style).*?</\1>", "", t)
    txt = re.sub(r"(?s)<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    q = len(re.findall(r"答[：:]", txt))
    flag = "QA" if q else "--"
    print(f"[{st}] {flag} ansMarks={q:3d} len={len(t):6d} {u}")
    print(f"        {txt[:140]}")
    time.sleep(0.5)
