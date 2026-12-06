# -*- coding: utf-8 -*-
"""S4 页面正文抽取（调试用）：url -> 清洗后文本行。"""
import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _s4_probe import decode, fetch  # noqa: E402


def to_text(raw: bytes) -> str:
    t = decode(raw)
    t = re.sub(r"(?is)<(script|style|noscript).*?</\1>", "", t)
    t = re.sub(r"(?is)<!--.*?-->", "", t)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|td|section|article)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ").replace("\u3000", "　")
    return "\n".join(ln.strip() for ln in t.splitlines() if ln.strip())


if __name__ == "__main__":
    raw, st = fetch(sys.argv[1])
    txt = to_text(raw)
    print(f"--- {st} {len(txt)} chars ---")
    print(txt)
