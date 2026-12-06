# -*- coding: utf-8 -*-
"""合并 s3a / s3b / s3c 为统一的 S3 合同评测集。

剔除规则：
- s3b 中 attendees 为空且 transcript < 150 字的条目（对合同不可用）
保留全部 s3a（逐字）与 s3c（摘编，须按 transcript_basis 区分使用）。
"""
import json
import statistics
import sys
from collections import Counter
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
SRC = [
    ("s3a", "s3a-eval-set-v1.jsonl", "发布会实录（逐字）"),
    ("s3b", "s3b-eval-set-v1.jsonl", "会议开放（列席发言）"),
    ("s3c", "s3c-eval-set-v1.jsonl", "人大审议（摘编）"),
]

merged, dropped = [], []
for tag, fname, label in SRC:
    p = DIR / fname
    if not p.exists():
        print(f"[SKIP] {fname} 不存在")
        continue
    for ln in p.read_text("utf-8").splitlines():
        if not ln.strip():
            continue
        r = json.loads(ln)
        if tag == "s3b":
            if not (r["input"].get("attendees")) and len(r["input"].get("transcript") or "") < 150:
                dropped.append((r["id"], "attendees 空且 transcript<150"))
                continue
        r["sub_set"] = tag
        r["sub_set_label"] = label
        merged.append(r)

out = DIR / "s3-contract-eval-v1.jsonl"
out.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in merged) + "\n", encoding="utf-8")

print(f"合并 {len(merged)} 条 -> {out.name}（剔除 {len(dropped)} 条）")
for d in dropped:
    print("  剔除:", d[0], d[1])

print("\n== 按子集 ==")
for tag, _, label in SRC:
    rs = [r for r in merged if r["sub_set"] == tag]
    if not rs:
        continue
    tb = Counter(r["provenance"].get("transcript_basis") for r in rs)
    hd = Counter(r["expected"].get("has_decisions") for r in rs)
    tl = [len(r["input"]["transcript"]) for r in rs]
    print(f"  {tag} {label:<18} n={len(rs):>2}  transcript={dict(tb)}  has_decisions={dict(hd)}  "
          f"transcript 中位={int(statistics.median(tl))} 字")

print("\n== 合同四字段完整率（全会话集口径）==")
for field in ("meeting_title", "meeting_time", "attendees", "transcript"):
    ok = sum(1 for r in merged if r["input"].get(field))
    print(f"  {field:<14} {ok}/{len(merged)} = {ok/len(merged):.1%}")

print("\n== 决议覆盖 ==")
td = sum(1 for r in merged if r["expected"].get("has_decisions"))
print(f"  有决议 {td} 条 / 无决议 {len(merged)-td} 条")
print(f"  decisions 合计 {sum(len(r['expected'].get('decisions') or []) for r in merged)} 条")
print(f"  action_items 合计 {sum(len(r['expected'].get('action_items') or []) for r in merged)} 条")
print(f"\n唯一 id: {len({r['id'] for r in merged})}/{len(merged)}")
