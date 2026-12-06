# -*- coding: utf-8 -*-
"""S3 校验（行级口径）：金标每一行必须在会议页中按序出现，且两侧 URL 可访问。

为什么不用整段子串：岱岳等站点的正文被「公众列席/相关文件/议题解读」导航块分隔，
整段连续子串不成立；行级按序出现等价于「金标没有一个字是页面里没有的」。
"""
import html
import io
import json
import re
import statistics
import sys
import time
import urllib.request
import zipfile
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
rows = [json.loads(ln) for ln in open("s3-eval-set-v2.jsonl", encoding="utf-8") if ln.strip()]
DEC = re.compile(r"会议(确定|原则同意|同意|要求|指出|议定)|经研究决定")


def norm(s: str) -> str:
    return re.sub(r"\s+", "", html.unescape(str(s or "")))


def fetch(url: str):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=45) as r:
        return r.status, r.read()


def page_lines(blob: bytes) -> list:
    raw = blob.decode("utf-8", "ignore")
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


print(f"== 结构（{len(rows)} 条）==")
print("  origin:", dict(Counter(r.get("origin") for r in rows)))
print("  real_level:", dict(Counter(r.get("real_level") for r in rows)))
print("  source:", dict(Counter(d.get("source") for r in rows for d in r["input"]["documents"])))
print("  缺两侧 URL:", [r["id"] for r in rows if not (r["provenance"].get("meeting_url") and r["provenance"].get("input_url"))] or "无")
print("  重复 id:", [k for k, v in Counter(r["id"] for r in rows).items() if v > 1] or "无")

m200 = i200 = line_ok = 0
fail = []
for n, r in enumerate(rows, 1):
    p = r["provenance"]
    try:
        st, blob = fetch(p["meeting_url"])
        m200 += st == 200
        lines = page_lines(blob)
    except Exception as exc:  # noqa: BLE001
        fail.append((r["id"], "meeting_url", repr(exc)[:36]))
        continue
    try:
        st2, blob2 = fetch(p["input_url"])
        i200 += st2 == 200
    except Exception as exc:  # noqa: BLE001
        fail.append((r["id"], "input_url", repr(exc)[:36]))

    # 行级按序校验
    gold_lines = [ln.strip() for ln in r["expected"]["gold_answer"].splitlines() if ln.strip()]
    j, bad = 0, 0
    for gl in gold_lines:
        k = next((x for x in range(j, len(lines)) if lines[x] == gl), None)
        if k is None:
            bad += 1
        else:
            j = k + 1
    if bad == 0:
        line_ok += 1
    else:
        fail.append((r["id"], "gold_line", f"{bad}/{len(gold_lines)} 行未按序命中"))
    time.sleep(0.15)
    if n % 20 == 0:
        print(f"      {n}/{len(rows)} ...")

print(f"\n  meeting_url 200: {m200}/{len(rows)}")
print(f"  input_url  200: {i200}/{len(rows)}")
print(f"  **金标行级按序命中: {line_ok}/{len(rows)}**")
if fail:
    print(f"  失败 {len(fail)} 项（前 8）: {fail[:8]}")

gaps = [p["date_gap_days"] for p in (r["provenance"] for r in rows) if p.get("date_gap_days") is not None]
sc = [p["match_score"] for p in (r["provenance"] for r in rows) if p.get("match_score") is not None]
print(f"\n  日期差: n={len(gaps)} 中位={statistics.median(gaps)} max={max(gaps)} 超7天={sum(1 for g in gaps if abs(g) > 7)}")
print(f"  相似度: n={len(sc)} 中位={round(statistics.median(sc),3)} min={min(sc)}")
nodec = [r["id"] for r in rows if not DEC.search(r["expected"]["gold_answer"])]
print(f"\n  金标无「会议确定/要求」句式: {len(nodec)} 条（叙事体）")
