# -*- coding: utf-8 -*-
"""回滚受损金标 → 用「议题边界」重取原文片段（只增不改）。

背景：早期解析把 <15 字的行过滤掉（如「会议要求：」），金标因此非原文；
上一轮修复算法误用 rfind 导致吞入后续议题，本脚本先回滚再从备份恢复，再按
「金标首行 → 下一个议题标题之前」截取，保证只增不改。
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
BAK = Path("_cache/s3top/backup-v2-before-topup.jsonl")
rows = [json.loads(ln) for ln in SET.read_text("utf-8").splitlines() if ln.strip()]
bak = {r["id"]: r for r in (json.loads(ln) for ln in BAK.read_text("utf-8").splitlines() if ln.strip())}
print(f"当前 {len(rows)} 条，备份 {len(bak)} 条")

TOPIC = re.compile(r"^[一二三四五六七八九十]{1,3}、")
STOP = re.compile(r"(相关链接|扫一扫|【打印】|【关闭】|责任编辑|上一篇|下一篇)")


def norm(s: str) -> str:
    return re.sub(r"\s+", "", html.unescape(str(s or "")))


def page_lines(url: str) -> list:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=45) as r:
        raw = r.read().decode("utf-8", "ignore")
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


restored, repaired, failed = 0, [], []
for r in rows:
    rid = r["id"]
    if not r["provenance"].get("gold_repaired"):
        continue
    # 1) 从备份回滚
    if rid in bak:
        r["expected"]["gold_answer"] = bak[rid]["expected"]["gold_answer"]
        restored += 1
    r["provenance"].pop("gold_repaired", None)
    r["provenance"].pop("gold_repair_note", None)

    # 2) 按议题边界重取
    old = r["expected"]["gold_answer"]
    first = old.splitlines()[0].strip()
    try:
        lines = page_lines(r["provenance"]["meeting_url"])
    except Exception as exc:  # noqa: BLE001
        failed.append((rid, repr(exc)[:40]))
        continue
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
    new = "\n".join(lines[i0:i1]).strip()

    # 3) 只允许「只增不改」：旧金标每一行都必须出现在新片段里
    old_lines = [ln.strip() for ln in old.splitlines() if ln.strip()]
    new_lines_set = set(lines[i0:i1])
    missing = [ln for ln in old_lines if ln not in new_lines_set]
    if missing:
        failed.append((rid, f"旧金标有 {len(missing)} 行不在新片段内"))
        continue
    add = len(norm(new)) - len(norm(old))
    r["expected"]["gold_answer"] = new
    r["provenance"]["gold_repaired"] = True
    r["provenance"]["gold_repair_note"] = f"按议题边界重取原文，补齐被短行过滤丢弃的 {add} 字"
    repaired.append((rid, add))
    time.sleep(0.2)

SET.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
print(f"回滚 {restored} 条；按边界重取 {len(repaired)} 条；失败 {len(failed)} 条")
for i, a in repaired:
    print(f"  {i}  +{a} 字")
if failed:
    print("  失败:", failed)
