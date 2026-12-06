# -*- coding: utf-8 -*-
"""抽验子代理侦察报告的头号结论：岱岳区「议题解读 → 常务会议议定事项」是否成立。"""
import html
import re
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

PAIRS = [
    ("议题解读（应为部门汇报材料）", "http://www.daiyue.gov.cn/art/2026/8/17/art_280304_10414298.html"),
    ("常务会议（应为议定事项）", "http://www.daiyue.gov.cn/art/2026/8/17/art_267174_1121.html"),
]


def fetch(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, r.read().decode("utf-8", "ignore")


def body_text(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    # 去掉导航噪声：只保留长度 > 20 的行
    return "\n".join(ln for ln in lines if len(ln) > 20)


for label, url in PAIRS:
    print("=" * 70)
    print(label, "\n", url)
    try:
        status, raw = fetch(url)
        txt = body_text(raw)
        print(f"HTTP {status}  html {len(raw)} bytes  正文 {len(txt)} 字")
        hits = {k: txt.count(k) for k in ("会议确定", "会议要求", "汇报如下", "会议指出", "原则同意")}
        print("关键词:", hits)
        print("--- 正文前 500 字 ---")
        print(txt[:500])
    except Exception as exc:  # noqa: BLE001
        print("[ERR]", repr(exc))
