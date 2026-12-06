# -*- coding: utf-8 -*-
"""核查德城区「视频回放 / 议定事项」是否构成同一场会的成对数据。"""
import html
import re
import sys
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://decheng.gov.cn/n30631877/n49598364/n49600792/n49718592/n49718607"
VIDEO = BASE + "/n67668634/c101421261/content.html"   # 2026 第4次 视频
ITEMS = BASE + "/n49718812/c101353272/content.html"   # 2026 第4次 议定事项
AGENDA = BASE + "/n49718738/index.html"               # 会议议题
ATTEND = BASE + "/n49718807/index.html"               # 列席情况
ADVICE = BASE + "/n86249385/index.html"               # 列席代表意见


def get(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")


def text_of(raw: str) -> list[str]:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


def main() -> int:
    hv = get(VIDEO)
    print("=== 视频页媒体引用 ===")
    urls = set(re.findall(r'''(?:src|href|data-url|data-src)\s*=\s*["']([^"']*(?:mp4|m3u8|player|video)[^"']*)''', hv, re.I))
    if not urls:
        print("（页面正文无媒体地址，播放器由脚本注入）")
    for u in list(urls)[:10]:
        print("  ", u[:160])
    print("  body 文本长度:", len("".join(text_of(hv))))

    hd = get(ITEMS)
    lines = text_of(hd)
    idx = max((i for i, l in enumerate(lines) if "议定事项" in l), default=0)
    print("\n=== 议定事项页正文 ===")
    for ln in lines[idx: idx + 40]:
        if len(ln) > 1 and "网站" not in ln:
            print(ln[:200])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
