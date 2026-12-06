# -*- coding: utf-8 -*-
"""S3 金标修复 v4：回滚 → 严格边界重取（禁止吞入导航/下一议题）。

停止条件（任一命中即停）：
  1) 再次出现金标首行（页面正文渲染两遍）
  2) 下一个议题标题（一、二、…）
  3) 页脚/导航词（公众列席、相关文件、议题解读、会议视频、关闭…）
并做三重校验：旧金标逐行 ⊆ 新片段；新片段不含议题标题；不含导航词。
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

TOPIC = re.compile(r"^[一二三四五六七八九十]{1,3}、")
NAV = {"公众列席", "相关文件", "议题解读", "会议视频", "关闭", "打印", "扫一扫在手机打开当前页"}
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
    _cache[url] = [ln.strip() for ln in t.splitlines() if ln.strip()]
    return _cache[url]


# 回滚：恢复备份里的原始金标（含已知的短行缺失），清掉修复标记
restored = 0
for r in rows:
    if r["id"] in bak:
        r["expected"]["gold_answer"] = bak[r["id"]]
        r["provenance"].pop("gold_repaired", None)
        r["provenance"].pop("gold_repair_note", None)
        restored += 1
print(f"回滚 {restored} 条到备份原状")

ok = fixed = 0
failed = []
for r in rows:
    gold = r["expected"]["gold_answer"]
    lines = page_lines(r["provenance"]["meeting_url"])
    if norm(gold) and norm(gold) in norm("".join(lines)):
        ok += 1
        continue
    first = [ln.strip() for ln in gold.splitlines() if ln.strip()][0]
    i0 = next((i for i, ln in enumerate(lines) if ln == first), None)
    if i0 is None:
        failed.append((r["id"], "首行未定位"))
        continue
    i1 = len(lines)
    for j in range(i0 + 1, len(lines)):
        ln = lines[j]
        if ln == first or TOPIC.match(ln) or ln in NAV or STOP.search(ln):
            i1 = j
            break
    seg = lines[i0:i1]
    old_lines = [ln.strip() for ln in gold.splitlines() if ln.strip()]
    if any(ln not in set(seg) for ln in old_lines):
        failed.append((r["id"], "旧金标有行不在新片段"))
        continue
    if any(TOPIC.match(ln) for ln in seg[1:]):
        failed.append((r["id"], "新片段含议题标题"))
        continue
    if any(ln in NAV for ln in seg):
        failed.append((r["id"], "新片段含导航词"))
        continue
    new = "\n".join(seg).strip()
    r["expected"]["gold_answer"] = new
    r["provenance"]["gold_repaired"] = True
    r["provenance"]["gold_repair_note"] = f"按严格议题边界重取，补齐被丢弃的短行（+{len(norm(new))-len(norm(gold))} 字）"
    fixed += 1
    print(f"  [fix] {r['id']}  {len(gold)} -> {len(new)} 字")

SET.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in rows) + "\n", encoding="utf-8")
print(f"\n已逐字 {ok}   修复 {fixed}   失败 {len(failed)}")
if failed:
    print("  失败:", failed)
