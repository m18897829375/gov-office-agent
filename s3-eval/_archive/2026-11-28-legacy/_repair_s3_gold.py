# -*- coding: utf-8 -*-
"""修复 S3 金标：早期解析把 <15 字的行过滤掉了（如「会议要求：」），导致金标非原文。

修复方式：回到会议页，按行重取「金标首句 → 金标末句」之间的**完整连续片段**，
保留真实换行，不插入任何页面里没有的字。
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
P = Path("s3-eval-set-v2.jsonl")
rows = [json.loads(ln) for ln in P.read_text("utf-8").splitlines() if ln.strip()]


def norm(s: str) -> str:
    return re.sub(r"\s+", "", html.unescape(str(s or "")))


def page_lines(url: str) -> list:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=45) as r:
        raw = r.read().decode("utf-8", "ignore")
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]   # ★ 不再按长度过滤


def repair(url: str, gold: str):
    lines = page_lines(url)
    g = norm(gold)
    head, tail = g[:24], g[-24:]
    # 起点：第一个「归一化后是金标开头」的行
    i0 = None
    for i, ln in enumerate(lines):
        if norm(ln) and g.startswith(norm(ln)[: len(norm(ln))]) and norm(ln)[:16] == g[:16]:
            i0 = i
            break
    if i0 is None:
        return None, "找不到起始行"
    acc, i1, cut = "", None, 0
    for j in range(i0, len(lines)):
        acc += norm(lines[j])
        k = acc.rfind(tail)
        if k >= 0 and len(acc) >= len(g) - 30:
            i1, cut = j, len(acc) - (k + len(tail))
            break
        if len(acc) > len(g) + 800:
            break
    if i1 is None:
        return None, "找不到结束行"
    parts = lines[i0:i1 + 1]
    if cut:
        # 末行后面还接着下一议题的内容，按归一化字数裁掉
        last = parts[-1]
        parts[-1] = last[: max(0, len(last) - cut)] if cut < len(last) else ""
    text = "\n".join(p for p in parts if p)
    # 裁完后再确认一次
    if not text or tail not in norm(text):
        return None, "裁剪后校验失败"
    return text, None


fixed, failed, same = [], [], 0
for r in rows:
    url = r["provenance"]["meeting_url"]
    gold = r["expected"]["gold_answer"]
    try:
        lines_text = "\n".join(page_lines(url))
        if norm(gold) in norm(lines_text):
            same += 1
            continue
        new, err = repair(url, gold)
    except Exception as exc:  # noqa: BLE001
        failed.append((r["id"], repr(exc)[:50]))
        continue
    if not new:
        failed.append((r["id"], err))
        continue
    delta = len(norm(new)) - len(norm(gold))
    r["expected"]["gold_answer"] = new
    r["provenance"]["gold_repaired"] = True
    r["provenance"]["gold_repair_note"] = f"补回被短行过滤丢弃的 {delta} 字（如「会议要求：」），保留页面原换行"
    fixed.append((r["id"], delta))
    time.sleep(0.2)

P.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
print(f"已命中无需修: {same}   修复: {len(fixed)}   失败: {len(failed)}")
for i, d in fixed[:12]:
    print(f"  {i} 补回 {d} 字")
if failed:
    print("  失败:", failed[:8])
