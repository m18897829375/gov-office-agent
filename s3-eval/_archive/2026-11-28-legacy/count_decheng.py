# -*- coding: utf-8 -*-
"""统计德城区「会议公开」各栏目的实际条目数与附件密度。"""
import html
import re
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://decheng.gov.cn/n30631877/n49598364/n49600792/n49718592/n49718607"
COLS = {
    "会议议题": "/n49718738/index.html",
    "列席情况": "/n49718807/index.html",
    "议定事项及解读": "/n49718812/index.html",
    "视频回放": "/n67668634/index.html",
    "一图读懂": "/n67430928/index.html",
    "列席代表意见": "/n86249385/index.html",
    "政府全体会议": "/n68437392/index.html",
    "议题解读": "/n83849107/index.html",
}


def get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")


def main() -> int:
    print(f"{'栏目':<16}{'条目':>4}   最新日期      区间")
    total = 0
    for name, path in COLS.items():
        try:
            raw = get(BASE + path)
        except Exception as exc:  # noqa: BLE001
            print(f"{name:<16}  [ERR] {exc!r}")
            continue
        items = re.findall(
            r'href="([^"]*content\.html)"[^>]*>([^<]{4,80})</a>\s*(?:<[^>]+>\s*)*(\d{4}-\d{2}-\d{2})',
            raw,
        )
        if not items:
            items = [(u, t, d) for u, t, d in re.findall(
                r'href="([^"]*content\.html)"[^>]*>([^<]{4,80})</a>.*?(\d{4}-\d{2}-\d{2})', raw, re.S)]
        dates = sorted({d for _, _, d in items})
        total += len(items)
        span = f"{dates[0]} → {dates[-1]}" if dates else "—"
        latest = dates[-1] if dates else "—"
        print(f"{name:<16}{len(items):>4}   {latest}   {span}")
    print(f"\n合计条目 {total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
