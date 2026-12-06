# -*- coding: utf-8 -*-
"""探针 8：正文容器切片边界（容器结束处有哪些杂质）+ 引用挖掘可行性。"""
import html
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "s2"

files = [p for p in CACHE.glob("*.html") if p.name != "probe_article.html"]
target = None
for p in files:
    raw = p.read_text("utf-8", errors="ignore")
    if 'id="UCAP-CONTENT"' in raw and len(raw) > 60000:
        target = (p, raw)
        break
if not target:
    p = CACHE / "probe_article.html"
    target = (p, p.read_text("utf-8", errors="ignore"))

p, raw = target
print("file", p.name, "bytes", len(raw))
i = raw.find('id="UCAP-CONTENT"')
seg = raw[i:]
# 找容器结束之后的内容
for term in ['class="footer_txt', "footer_txt", "相关稿件", "扫一扫", "打印本页", "【关闭", "<!--"]:
    j = seg.find(term)
    print(f"  终止标记 {term!r} 首次出现在 seg+{j}")
j = seg.find("footer_txt")
print("\n=== 容器后 1200 字符（原样）===")
print(seg[max(0, j - 700): j + 700])

print("\n=== 引用挖掘测试：正文中的《…》（文号） ===")
body = re.sub(r"(?is)<(script|style).*?</\1>", "", seg)
body = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", body)
body = re.sub(r"(?s)<[^>]+>", "", body)
body = html.unescape(body).replace("\u00a0", " ")
lines = [ln.strip() for ln in body.splitlines() if ln.strip()]
txt = "\n".join(lines)
print("正文文本前 200:", txt[:200].replace("\n", " / "))
CITE = re.compile(r"《([^》]{4,60})》(（|\()([\u4e00-\u9fa5]{1,12}〔\d{4}〕\d{1,4}号)(）|\))")
hits = CITE.findall(txt)
print("引用命中", len(hits))
for h in hits[:12]:
    print("   《%s》 %s" % (h[0], h[2]))
