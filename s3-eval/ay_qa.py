# -*- coding: utf-8 -*-
"""对 pairs.jsonl 做质量核对：金标完备性、对齐可疑项、字段统计。"""
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
rows = [json.loads(l) for l in (DIR / "pairs.jsonl").read_text("utf-8").splitlines() if l.strip()]

DUTY = re.compile(r"(牵头|负责|抓好|落实|推进|开展|建立|完善|限期|会同|配合)")
print(f"共 {len(rows)} 对\n")
hdr = f"{'pair_id':<22}{'date':<12}{'score':>6}{'in':>6}{'gold':>6}{'确定':>4}{'分工':>4}"
print(hdr)
print("-" * len(hdr))
bad = []
for r in rows:
    g = r["gold_text"]
    ok_det = "会议确定" in g or "会议原则同意" in g or "会议同意" in g
    duty = len(DUTY.findall(g))
    flag = not ok_det or duty < 2 or r["match_score"] < 0.7
    if flag:
        bad.append(r["pair_id"])
    print(f"{r['pair_id']:<22}{r['meeting_date']:<12}{r['match_score']:>6.3f}"
          f"{len(r['input_text']):>6}{len(g):>6}{'Y' if ok_det else 'N':>4}{duty:>4}"
          f"{'  <== 待查' if flag else ''}")

print(f"\n金标含“会议确定/同意”: {sum(1 for r in rows if ('会议确定' in r['gold_text'] or '会议同意' in r['gold_text'] or '会议原则同意' in r['gold_text']))}/{len(rows)}")
print(f"金标含分工类动词 ≥2: {sum(1 for r in rows if len(DUTY.findall(r['gold_text'])) >= 2)}/{len(rows)}")
print(f"match_score ≥0.8: {sum(1 for r in rows if r['match_score'] >= 0.8)}/{len(rows)}")
print(f"待查 {len(bad)} 条: {bad}")

print("\n" + "=" * 70)
for pid in bad[:3]:
    r = next(x for x in rows if x["pair_id"] == pid)
    print(f"\n### {pid}  score={r['match_score']}  {r['meeting_date']}")
    print("议题:", r["topic_title"][:90])
    print("输入:", r["input_title"][:90])
    print("金标:", r["gold_text"][:260].replace("\n", " "))
    print("输入首段:", r["input_text"][:200].replace("\n", " "))
