# -*- coding: utf-8 -*-
"""按 EVAL-RULES §6 校验 S1 真实政策问答集：结构 / 来源 / provenance / 逐字。"""
import html
import json
import re
import sys
import time
import urllib.request
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")

PATH = "s1-eval-set-v1.jsonl"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
rows = [json.loads(ln) for ln in open(PATH, encoding="utf-8") if ln.strip()]


def page_text(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t)
    return re.sub(r"\s+", "", t)


def norm(s: str) -> str:
    return re.sub(r"\s+", "", html.unescape(str(s or "")))


print(f"== 结构与来源（{len(rows)} 条）==")
bad_fields, bad_src, bad_level, bad_url = [], [], [], []
for r in rows:
    need = ["id", "scenario", "sub_scenario", "difficulty", "risk", "input", "query",
            "expected", "real_level", "provenance", "split", "origin"]
    if any(k not in r for k in need):
        bad_fields.append(r.get("id"))
    for d in r.get("input", {}).get("documents", []):
        if d.get("source") != "real_public":
            bad_src.append(r.get("id"))
    if r.get("real_level") not in ("L0", "L1"):
        bad_level.append((r.get("id"), r.get("real_level")))
    p = r.get("provenance", {})
    if not (p.get("answer_url") or "").startswith("http"):
        bad_url.append(r.get("id"))

print(f"  字段缺失: {bad_fields or '无'}")
print(f"  非 real_public 文档: {sorted(set(bad_src)) or '无'}")
print(f"  real_level 越界: {bad_level or '无'}")
print(f"  provenance 无 URL: {bad_url or '无'}")
print("  sub_scenario:", dict(Counter(r["sub_scenario"] for r in rows)))
print("  difficulty  :", dict(Counter(r["difficulty"] for r in rows)))
print("  split       :", dict(Counter(r["split"] for r in rows)))
print("  origin      :", dict(Counter(r["origin"] for r in rows)))

dups = [q for q, c in Counter(norm(r["query"]) for r in rows).items() if c > 1]
print(f"  重复问句: {len(dups)}")

print("\n== 逐字校验（实时抓 answer_url）==")
cache, q_ok, a_ok, http_bad, a_miss = {}, 0, 0, [], []
for i, r in enumerate(rows, 1):
    u = r["provenance"]["answer_url"]
    if u not in cache:
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30) as resp:
                cache[u] = (resp.status, page_text(resp.read().decode("utf-8", "ignore")))
            time.sleep(0.25)
        except Exception as exc:  # noqa: BLE001
            cache[u] = (0, "")
            http_bad.append((r["id"], repr(exc)[:60]))
    st, txt = cache[u]
    if st != 200:
        http_bad.append((r["id"], st))
        continue
    if norm(r["query"]) in txt:
        q_ok += 1
    else:
        a_miss.append((r["id"], "query"))
    if norm(r["expected"]["gold_answer"]) in txt:
        a_ok += 1
    else:
        a_miss.append((r["id"], "answer"))

n = len(rows)
print(f"  HTTP 非 200: {len(http_bad)} {http_bad[:5]}")
print(f"  query  逐字命中: {q_ok}/{n} = {q_ok/n:.1%}")
print(f"  answer 逐字命中: {a_ok}/{n} = {a_ok/n:.1%}")
if a_miss:
    print(f"  未命中明细（前 10）: {a_miss[:10]}")

docs = sum(1 for r in rows if r["input"]["documents"])
print(f"\n  带政策原文全文: {docs} 条")
lens = sorted(len(r["expected"]["gold_answer"]) for r in rows)
print(f"  gold_answer 长度 min/med/max: {lens[0]} / {lens[len(lens)//2]} / {lens[-1]}")

verdict = (not bad_fields and not bad_src and not bad_level and not bad_url
           and not http_bad and q_ok == n and a_ok / n >= 0.95)
print("\n== 结论 ==")
print("  " + ("PASS：符合 EVAL-RULES §6" if verdict else "REVIEW：存在不合规项，见上"))
