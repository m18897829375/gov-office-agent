# -*- coding: utf-8 -*-
"""探测岱岳区「常务会议公开」「议题解读」列表页结构。"""
import html
import re
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

LISTS = {
    "常务会议公开": "http://www.daiyue.gov.cn/col/col267174/index.html?number=TAB51010501",
    "议题解读": "http://www.daiyue.gov.cn/col/col280304/index.html?number=TAB51010503",
}


def fetch(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode("utf-8", "ignore")


def main() -> int:
    for name, url in LISTS.items():
        print("=" * 70)
        print(name, url)
        try:
            raw = fetch(url)
        except Exception as exc:  # noqa: BLE001
            print("  [ERR]", repr(exc))
            continue
        print(f"  html {len(raw)} bytes")

        # 所有 art 链接
        arts = re.findall(r'href="([^"]*art_\d+_\d+\.html)"[^>]*>(.*?)</a>', raw, re.S)
        print(f"  art 链接 {len(arts)} 个，前 8 条：")
        for href, title in arts[:8]:
            t = re.sub(r"<[^>]+>", "", title)
            t = html.unescape(t).strip()
            print(f"    {t[:50]:<52} {href}")

        # 分页线索
        pages = sorted(set(re.findall(r'(index_\d+\.html|createPageHTML\([^)]*\))', raw)))
        print("  分页线索:", pages[:6])

        # 是否有 JSON/AJAX
        for m in re.findall(r'["\']([^"\']*(?:dataproxy|jpage|\.json)[^"\']*)["\']', raw)[:5]:
            print("  ajax:", m[:100])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
