# -*- coding: utf-8 -*-
"""下载一份上会材料附件，确认是真实可解析的 docx。"""
import io
import re
import sys
import urllib.request
import zipfile
from urllib.parse import urljoin

sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://decheng.gov.cn/n30631877/n49598364/n49600792/n49718592/n49718607"
ITEMS = BASE + "/n49718812/c101353272/content.html"


def main() -> int:
    req = urllib.request.Request(ITEMS, headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    links = list(dict.fromkeys(re.findall(r'''href=["']([^"']+\.docx?)["']''', raw, re.I)))
    if not links:
        print("[FAIL] 无附件")
        return 1

    target = urljoin(ITEMS, links[-1])          # 最大的那份
    print("下载:", target[-90:])
    r = urllib.request.Request(target, headers={"User-Agent": "Mozilla/5.0"})
    blob = urllib.request.urlopen(r, timeout=60).read()
    print(f"字节: {len(blob)}  magic={blob[:4]!r}")

    if blob[:2] != b"PK":
        print("不是 zip/docx（可能是旧版 .doc 二进制）")
        return 0

    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        names = z.namelist()
        print("包内条目:", len(names), "含 document.xml:", "word/document.xml" in names)
        if "word/document.xml" in names:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
            txt = re.sub(r"<[^>]+>", "", xml)
            txt = re.sub(r"\s+", " ", txt).strip()
            print(f"正文 {len(txt)} 字，前 300 字：\n{txt[:300]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
