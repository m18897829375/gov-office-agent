# -*- coding: utf-8 -*-
"""S3 金标修复 v6：只补「小间隙」短行，跳过导航块。

对齐旧金标各行；相邻两行之间的间隙若 ≤40 字，则把间隙内的行补进来
（典型是「会议要求：」5 字）；若间隙很大（导航块/分页），则不补，
保持旧金标原样——宁可少一行连接词，也不把导航塞进金标。
"""
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
SET = Path("s3-eval-set-v2.jsonl")
BAK = Path("_cache/s3top/backup-v2-before-topup.jsonl")
rows = [json.loads(ln) for ln in SET.read_text("utf-8").splitlines() if ln.strip()]
bak = {r["id"]: r["expected"]["gold_answer"] for r in
       (json.loads(ln) for ln in BAK.read_text("utf-8").splitlines() if ln.strip())}
_cache = {}
GAP_LIMIT = 40


def norm(s: str) -> str:
    return re.sub(r"\s+", "", html.unescape(str(s or "")))


def page_lines(url: str) -> list:
    if url in _cache:
        return _cache[url]
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=45) as r:
        raw = r.read().decode("utf-8", "ignore")
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    _cache[url] = [ln.strip() for ln in t.splitlines() if ln.strip()]
    return _cache[url]


for r in rows:
    if r["id"] in bak:
        r["expected"]["gold_answer"] = bak[r["id"]]
        r["provenance"].pop("gold_repaired", None)
        r["provenance"].pop("gold_repair_note", None)

ok = fixed = 0
failed, skipped = [], []
for r in rows:
    gold = r["expected"]["gold_answer"]
    lines = page_lines(r["provenance"]["meeting_url"])
    if norm(gold) and norm(gold) in norm("".join(lines)):
        ok += 1
        continue
    old_lines = [ln.strip() for ln in gold.splitlines() if ln.strip()]
    i0 = next((i for i, ln in enumerate(lines) if ln == old_lines[0]), None)
    if i0 is None:
        failed.append((r["id"], "首行未定位"))
        continue
    out, j, missing, big_gap = [], i0, 0, False
    for oldline in old_lines:
        k = next((x for x in range(j, len(lines)) if lines[x] == oldline), None)
        if k is None:
            missing += 1
            continue
        gap = lines[j:k]
        gap_len = len(norm("".join(gap)))
        if gap_len <= GAP_LIMIT:
            out.extend(gap)
        elif gap_len > 0:
            big_gap = True
        out.append(lines[k])
        j = k + 1
    if missing:
        failed.append((r["id"], f"{missing} 行未对齐"))
        continue
    new = "\n".join(out).strip()
    add = len(norm(new)) - len(norm(gold))
    if add == 0:
        skipped.append((r["id"], "无小间隙可补，保留原样"))
        continue
    r["expected"]["gold_answer"] = new
    r["provenance"]["gold_repaired"] = True
    r["provenance"]["gold_repair_note"] = f"补回 {add} 字短行（如「会议要求：」），跨导航块不补"
    fixed += 1
    print(f"  [fix] {r['id']}  {len(gold)} -> {len(new)} 字  (+{add})")

SET.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
print(f"\n已逐字 {ok}；修复 {fixed}；无需修 {len(skipped)}；失败 {len(failed)}")
for s in skipped[:8]:
    print("  保留原样:", s)
if failed:
    print("  失败:", failed)
