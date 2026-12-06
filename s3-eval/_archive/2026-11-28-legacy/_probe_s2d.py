# -*- coding: utf-8 -*-
"""探针 4：正文页容器结构。"""
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
raw = (DIR / "_cache" / "s2" / "probe_article.html").read_text("utf-8", errors="ignore")
print("bytes", len(raw))
for pat in ["pages_content", "UCAP-CONTENT", "TRS_Editor", 'class="article', 'id="content', "article", "TRS_UEDITOR", "Custom_UnionStyle"]:
    print(f"  {pat!r} -> {raw.count(pat)}")

i = raw.find("UCAP-CONTENT")
print("--- around UCAP-CONTENT at", i, "---")
print(raw[max(0, i - 400): i + 700] if i > 0 else "not found")

print("\n=== all div id/class near body ===")
for m in re.finditer(r'<(div|td|article)\s+[^>]*?(?:id|class)="([^"]{0,60})"', raw):
    if re.search(r"(content|article|zoom|txt|body|editor)", m.group(2), re.I):
        print("  ", m.group(1), m.group(2), "@", m.start())
