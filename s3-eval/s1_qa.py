# -*- coding: utf-8 -*-
"""成品自检：噪声残留 / 问句形态 / 重复 / 长度。"""
import json
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")
recs = [json.loads(ln) for ln in open("s1-eval-set-v1.jsonl", encoding="utf-8")]

NOISE = ["问：", "答：", "首页", "无障碍", "浏览次数", "来源：", "分享", "打印", "扫一扫",
         "网站标识码", "ICP", "主办", "国务院部门网站", "评论", "验证码", "当前位置"]
print("== 噪声扫描 ==")
for r in recs:
    a = r["expected"]["gold_answer"]
    hit = [n for n in NOISE if n in a]
    if hit:
        print(f"  {r['id']} {r['origin']} 命中 {hit}")
        print("     ", a[:120])
print("== 问句形态 ==")
bad = [r for r in recs if not r["query"].rstrip().endswith(("？", "?"))]
for r in bad:
    print(f"  {r['id']} {r['query']}")
print(f"  不以问号结尾：{len(bad)}")
print("== 重复问句/答案 ==")
qs, dup = set(), 0
for r in recs:
    k = re.sub(r"\s", "", r["query"])
    if k in qs:
        dup += 1
        print("  dup query:", r["id"], r["query"][:40])
    qs.add(k)
print("  重复问句", dup)
print("== 答案长度分布 ==")
lens = sorted(len(r["expected"]["gold_answer"]) for r in recs)
print("  min", lens[0], "p25", lens[len(lens)//4], "median", lens[len(lens)//2],
      "max", lens[-1], "<100字", sum(1 for x in lens if x < 100))
print("== 问句中残留前缀 ==")
for r in recs:
    if re.match(r"^[：:、]|^【", r["query"]):
        print("  ", r["id"], r["query"][:50])
print("== URL 唯一性 ==")
print("  唯一 answer_url:", len({r["provenance"]["answer_url"] for r in recs}), "/", len(recs))
print("== 站点分布 ==")
from collections import Counter
print(" ", dict(Counter(r["origin"] for r in recs)))
print("== forbidden_claims 条数 ==")
print(" ", dict(Counter(len(r["expected"]["forbidden_claims"]) for r in recs)))
print("== required_citations 为空 ==")
print(" ", sum(1 for r in recs if not r["expected"]["required_citations"]))
