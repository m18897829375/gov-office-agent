# -*- coding: utf-8 -*-
"""检查德城区常务会议「上会材料附件」是否可下载——这决定能否构成纯文本成对数据。"""
import re
import sys
import urllib.request
from urllib.parse import urljoin

sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://decheng.gov.cn/n30631877/n49598364/n49600792/n49718592/n49718607"
ITEMS = BASE + "/n49718812/c101353272/content.html"


def main() -> int:
    req = urllib.request.Request(ITEMS, headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")

    links = re.findall(r'''href=["']([^"']+\.(?:docx?|pdf|xlsx?))["']''', raw, re.I)
    links = list(dict.fromkeys(links))
    print(f"附件链接 {len(links)} 个：")
    for ln in links[:12]:
        full = urljoin(ITEMS, ln)
        try:
            r = urllib.request.Request(full, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(r, timeout=30) as resp:
                size = int(resp.headers.get("Content-Length", 0))
                print(f"  [{resp.status}] {size/1024:8.1f} KB  {ln[:70]}")
        except Exception as exc:  # noqa: BLE001
            print(f"  [ERR] {ln[:70]}  {exc!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
