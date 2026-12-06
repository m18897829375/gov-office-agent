# -*- coding: utf-8 -*-
"""确认德城区常务会议视频是完整录像还是新闻剪辑。"""
import re
import sys
import urllib.request
from urllib.parse import urljoin

sys.stdout.reconfigure(encoding="utf-8")

BASE = "http://decheng.gov.cn/n30631877/n49598364/n49600792/n49718592/n49718607"
VIDEO = BASE + "/n67668634/c101421261/content.html"


def head(url: str):
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, dict(r.headers)


def main() -> int:
    req = urllib.request.Request(VIDEO, headers={"User-Agent": "Mozilla/5.0"})
    raw = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")

    # 找到 mp4 的完整地址（含相对路径上下文）
    m = re.search(r'''["']([^"']*?[0-9a-f]{20,}_\d+\.mp4)["']''', raw)
    if not m:
        print("[FAIL] 没找到 mp4 引用")
        return 1
    src = m.group(1)
    full = urljoin(VIDEO, src)
    print("src       :", src)
    print("full url  :", full)
    print("--- 上下文 ---")
    print(raw[max(0, m.start() - 400): m.end() + 200].replace("\n", " ")[:700])

    try:
        status, headers = head(full)
        size = int(headers.get("Content-Length", 0))
        print(f"HEAD      : {status}  Content-Length={size} bytes ({size/1024/1024:.1f} MB)")
        print("Content-Type:", headers.get("Content-Type"))
        # 粗略估算时长：政务会议录像常见 1.5–3 Mbps
        for mbps in (1.5, 2.0, 3.0):
            print(f"  若码率 {mbps} Mbps → 约 {size*8/mbps/1e6/60:.1f} 分钟")
    except Exception as exc:  # noqa: BLE001
        print("HEAD 失败:", repr(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
