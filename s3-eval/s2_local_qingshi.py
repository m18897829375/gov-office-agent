# -*- coding: utf-8 -*-
"""抓取地方门户的「请示」候选，落原文并打印摘要，供人工复核后建集。"""
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
OUT = Path("_cache/s2q")
OUT.mkdir(parents=True, exist_ok=True)

CANDIDATES = [
    ("dpz", "东平镇·水稻种植补贴", "https://shcm.gov.cn/govxxgk/dpz/2025-07-30/1d7cdd52-ada5-414a-b9fd-cf5dc59c1d90.html"),
    ("hqz", "黑泉镇·避险搬迁补助", "http://www.gaotai.gov.cn/zfxxgk/gzzfxxgk/hqz/zdgkwj_hqz/202502/t20250227_1363124.html"),
    ("ghz", "光华镇·办公楼不动产登记", "http://xxgk.tonghuaxian.gov.cn/xz6/gh/xbxxgkml_13797/202601/t20260114_763113.html"),
    ("ljz", "罗泾镇·土地整治搬迁补偿", "https://xxgk.shbsq.gov.cn/article.html?infoid=90f4f2cb-b4a0-4fc1-b758-d450e6232531"),
    ("xbz", "新坝镇·避险搬迁补助", "http://www.gaotai.gov.cn/zfxxgk/gzzfxxgk/xbz/zdgkwj_xbz/202507/t20250729_1433080.html"),
    ("taz", "同安镇·产业振兴配套资金", "https://www.yongtai.gov.cn/xjwz/zwgk/zfxxgk/dfbmptlj/xzrmzf/taz/fdzdgknr/gclsgjgyncgzzcdqk/202506/t20250620_5036382.htm"),
    ("cjz", "陈家镇·设施菜田资金", "https://shcm.gov.cn/govxxgk/cjz/2025-03-13/1178869c-a66d-43e5-ab18-a1901ec09f2f.html"),
    ("xlz", "兴林镇·蓝莓防雹棚资金", "http://xxgk.tonghuaxian.gov.cn/xz6/xl/xbxxgkml_13797/202601/t20260108_761986.html"),
    ("sez", "沙耳乡·乡志编纂费", "http://www.abjinchuan.gov.cn/abxxgk/c105330/202512/13c5861e37c34d159ab1ef65d599473e.shtml"),
    ("xlz2", "兴林镇·人居环境整治资金", "http://xxgk.tonghuaxian.gov.cn/xz6/xl/xbxxgkml_13797/202601/t20260108_761994.html"),
]

NAV = re.compile(r"(政府信息公开|无障碍|长者助手|高级搜索|搜索位置|按时间|按相关度|打印本页|关闭本页|扫一扫|分享到|主办单位|网站标识码|ICP备|公网安备|信息来源|发布时间)")


def fetch(url: str) -> str:
    for enc in ("utf-8", "gb18030"):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=40) as r:
                return r.read().decode(enc, "ignore")
        except Exception:  # noqa: BLE001
            continue
    raise RuntimeError("fetch failed")


def body(raw: str) -> list:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|br)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


def grab(url: str):
    raw = fetch(url)
    lines = body(raw)
    title = next((ln for ln in lines if ln.endswith("的请示") and 8 < len(ln) < 80), "")
    if not title:
        title = next((ln for ln in lines if "请示" in ln and 8 < len(ln) < 80), "")
    # 正文：从标题后开始，去掉导航行
    idx = lines.index(title) if title in lines else 0
    core = [ln for ln in lines[idx + 1:] if not NAV.search(ln)]
    # 主送：第一行以「：」结尾
    to_line = next((ln for ln in core if ln.endswith("：") and len(ln) < 60), "")
    pcode = next((m.group(0) for ln in lines for m in [re.search(r"[\u4e00-\u9fa5]{1,10}〔\d{4}〕\s*\d+\s*号", ln)] if m), "")
    pub = next((m.group(0) for ln in lines for m in [re.search(r"20\d{2}[-年]\s*\d{1,2}[-月]\s*\d{1,2}", ln)] if m), "")
    text = "\n".join(core)
    return {"url": url, "title": title, "to": to_line, "pcode": pcode,
            "date": pub, "lines": len(core), "chars": len(text), "text": text}


results = []
for key, label, url in CANDIDATES:
    try:
        d = grab(url)
        (OUT / f"{key}.txt").write_text(
            f"TITLE: {d['title']}\nURL: {url}\nTO: {d['to']}\nPCODE: {d['pcode']}\nDATE: {d['date']}\n\n{d['text']}",
            encoding="utf-8")
        results.append({k: v for k, v in d.items() if k != "text"})
        print(f"[OK] {key:<5} {label:<18} chars={d['chars']:>5} title={d['title'][:34]}")
        print(f"       主送={d['to'][:40]}  文号={d['pcode']}  日期={d['date']}")
    except Exception as exc:  # noqa: BLE001
        print(f"[ERR] {key:<5} {label:<18} {exc!r}")
        results.append({"url": url, "error": repr(exc)[:80]})
    time.sleep(0.4)

Path(OUT / "_summary.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
print(f"\n落盘 {OUT}")
