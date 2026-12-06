# -*- coding: utf-8 -*-
"""按 EVAL-RULES §6 校验 S5 字段抽取集：来源 / 字段逐字 / 主送空值合理性。"""
import html
import json
import re
import sys
import time
import urllib.request
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
rows = [json.loads(ln) for ln in open("s5-eval-set-v1.jsonl", encoding="utf-8") if ln.strip()]
NO_TO = re.compile(r"(条例|规定|办法|细则)$")


def page_text(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    return html.unescape(t)


def norm(s: str) -> str:
    return re.sub(r"\s+", "", html.unescape(str(s or "")))


print(f"== S5 结构（{len(rows)} 条）==")
print("  难度:", dict(Counter(r["difficulty"] for r in rows)))
print("  split:", dict(Counter(r["split"] for r in rows)))
print("  real_level:", dict(Counter(r["real_level"] for r in rows)))
print("  source:", dict(Counter(d.get("source") for r in rows for d in r["input"]["documents"])))
bad_schema = [r["id"] for r in rows if not all(k in r for k in
              ("id", "scenario", "sub_scenario", "input", "query", "expected", "provenance"))]
print(f"  字段缺失: {bad_schema or '无'}")
dups = [u for u, c in Counter(r["provenance"]["url"] for r in rows).items() if c > 1]
print(f"  重复 URL: {len(dups)}")

print("\n== 金标字段逐字校验（对 input.documents 正文）==")
fail_field, fail_to = [], []
for r in rows:
    doc = norm(r["input"]["documents"][0]["text"])
    gold = json.loads(r["expected"]["gold_answer"])
    for k in ("标题", "发文字号", "发文机关", "主送机关"):
        v = gold[k]
        if v and norm(v) not in doc:
            fail_field.append((r["id"], k, v[:24]))
    if not gold["主送机关"] and not NO_TO.search(gold["标题"]):
        fail_to.append((r["id"], gold["标题"][:24]))
print(f"  文本字段未命中: {len(fail_field)} {fail_field[:5]}")
print(f"  主送为空但体裁非条例/规定: {len(fail_to)} {fail_to[:5]}")
print(f"  成文日期缺失: {sum(1 for r in rows if not json.loads(r['expected']['gold_answer'])['成文日期'])}")
print(f"  主送为空条数: {sum(1 for r in rows if not json.loads(r['expected']['gold_answer'])['主送机关'])}")

print("\n== 原文可回溯（实时抓 provenance.url）==")
ok, bad = 0, []
for r in rows:
    doc = norm(r["input"]["documents"][0]["text"])
    try:
        with urllib.request.urlopen(urllib.request.Request(r["provenance"]["url"], headers=UA), timeout=40) as resp:
            page = norm(page_text(resp.read().decode("utf-8", "ignore")))
        if doc and doc in page:
            ok += 1
        else:
            bad.append((r["id"], "正文非页面子串"))
        time.sleep(0.2)
    except Exception as exc:  # noqa: BLE001
        bad.append((r["id"], repr(exc)[:40]))
print(f"  正文原文命中: {ok}/{len(rows)}")
if bad:
    print(f"  失败: {bad[:6]}")

verdict = not bad_schema and not fail_field and not fail_to and ok == len(rows)
print("\n== 结论 ==")
print("  " + ("PASS：符合 EVAL-RULES §6（L0 自动金标）" if verdict else "REVIEW：见上"))
