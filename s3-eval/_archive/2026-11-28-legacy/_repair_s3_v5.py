# -*- coding: utf-8 -*-
"""S3 金标修复 v5：按旧金标行序对齐，补齐中间被丢弃的短行（不前伸、不吞导航）。

算法：
  j = i0（旧金标首行在页面中的位置）
  对旧金标的每一行 oldline：
      在页面里从 j 起找到下一个与 oldline 完全相同的行 k
      out 收入 lines[j..k]（含中间被短行过滤丢掉的「会议要求：」等）
      j = k + 1
  → 结果恰好覆盖旧金标的时间跨度，只在中间补行，不在尾部扩张。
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


restored = 0
for r in rows:
    if r["id"] in bak:
        r["expected"]["gold_answer"] = bak[r["id"]]
        r["provenance"].pop("gold_repaired", None)
        r["provenance"].pop("gold_repair_note", None)
        restored += 1

ok = fixed = 0
failed = []
for r in rows:
    gold = r["expected"]["gold_answer"]
    lines = page_lines(r["provenance"]["meeting_url"])
    if norm(gold) and norm(gold) in norm("".join(lines)):
        ok += 1
        continue
    old_lines = [ln.strip() for ln in gold.splitlines() if ln.strip()]
    first = old_lines[0]
    i0 = next((i for i, ln in enumerate(lines) if ln == first), None)
    if i0 is None:
        failed.append((r["id"], "首行未定位"))
        continue
    out, j, miss = [], i0, 0
    for oldline in old_lines:
        k = next((x for x in range(j, len(lines)) if lines[x] == oldline), None)
        if k is None:
            miss += 1
            continue
        out.extend(lines[j:k + 1])
        j = k + 1
    if miss:
        failed.append((r["id"], f"{miss} 行未对齐"))
        continue
    new = "\n".join(out).strip()
    add = len(norm(new)) - len(norm(gold))
    r["expected"]["gold_answer"] = new
    r["provenance"]["gold_repaired"] = True
    r["provenance"]["gold_repair_note"] = f"按行序对齐补齐被丢弃的短行（+{add} 字），不改变首尾"
    fixed += 1
    print(f"  [fix] {r['id']}  {len(gold)} -> {len(new)} 字")

SET.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
print(f"\n回滚 {restored} 条；已逐字 {ok}；修复 {fixed}；失败 {len(failed)}")
if failed:
    print("  失败:", failed)
