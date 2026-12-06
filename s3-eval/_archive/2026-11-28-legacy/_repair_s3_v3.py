# -*- coding: utf-8 -*-
"""S3 金标修复：对「非页面原文」的条目，按议题边界重取连续片段。

判定：把会议页所有行拼起来后，旧金标（去掉换行）不是其子串 → 需要修。
修复：从金标首行所在位置起，取到下一个议题标题（或页脚）之前，逐行拼接。
约束：旧金标的每一行都必须出现在新片段中（只增不改）。
"""
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
SET = Path("s3-eval-set-v2.jsonl")
rows = [json.loads(ln) for ln in SET.read_text("utf-8").splitlines() if ln.strip()]

TOPIC = re.compile(r"^[一二三四五六七八九十]{1,3}、")
STOP = re.compile(r"(相关链接|扫一扫|【打印】|【关闭】|责任编辑|上一篇|下一篇)")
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
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    _cache[url] = lines
    return lines


ok = need = fixed = 0
failed = []
for r in rows:
    rid = r["id"]
    gold = r["expected"]["gold_answer"]
    lines = page_lines(r["provenance"]["meeting_url"])
    if norm(gold) and norm(gold) in norm("".join(lines)):
        ok += 1
        continue
    need += 1
    first = [ln.strip() for ln in gold.splitlines() if ln.strip()][0]
    i0 = next((i for i, ln in enumerate(lines) if ln == first), None)
    if i0 is None:
        i0 = next((i for i, ln in enumerate(lines) if norm(first) and norm(first) in norm(ln)), None)
    if i0 is None:
        failed.append((rid, "首行未定位"))
        continue
    i1 = len(lines)
    for j in range(i0 + 1, len(lines)):
        if TOPIC.match(lines[j]) or STOP.search(lines[j]):
            i1 = j
            break
    seg = lines[i0:i1]
    old_lines = [ln.strip() for ln in gold.splitlines() if ln.strip()]
    missing = [ln for ln in old_lines if ln not in set(seg)]
    if missing:
        failed.append((rid, f"旧金标 {len(missing)} 行不在新片段内"))
        continue
    new = "\n".join(seg).strip()
    add = len(norm(new)) - len(norm(gold))
    r["expected"]["gold_answer"] = new
    r["provenance"]["gold_repaired"] = True
    r["provenance"]["gold_repair_note"] = f"按议题边界重取原文，补齐被短行过滤丢弃的 {add} 字"
    fixed += 1
    print(f"  [fix] {rid} +{add} 字 -> {len(new)} 字")

SET.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
print(f"\n原本已逐字: {ok}   需修: {need}   修复: {fixed}   失败: {len(failed)}")
if failed:
    print("  失败:", failed)
