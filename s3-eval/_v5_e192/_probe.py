# -*- coding: utf-8 -*-
"""一次性探针：打印 9+6 条盲区样本的 材料/gold/输出 片段，供 v5 规则设计取样。"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
D = Path(__file__).resolve().parent.parent


def load(name):
    return {x["id"]: x for x in (json.loads(l) for l in
            (D / name).read_text(encoding="utf-8").splitlines() if l.strip())}


S1 = load("s1-eval-set-v1.jsonl")
S2 = load("s2-eval-set-v1.2.jsonl")
S3 = load("s3-eval-set-v2.jsonl")

WANT = [
    (S1, "s1-real-0001", "runs/s1-v1"),
    (S1, "s1-real-0034", "runs/s1-v1"),
    (S1, "s1-real-0027", "runs/s1-v1"),
    (S2, "s2-real-0003", "runs/s2-v1.2"),
    (S2, "s2-real-0011", "runs/s2-v1.1"),
    (S2, "s2-real-0005", "runs/s2-v1.2"),
    (S3, "s3-real-0001", "runs/agent-s3-v4"),
    (S3, "s3-dc-0032", "runs/agent-s3-v4"),
    (S3, "s3-dc-0007", "runs/agent-s3-v4"),
    (S3, "s3-lx-0005", "runs/agent-s3-v4"),
    (S3, "s3-lx-0015", "runs/agent-s3-v4"),
    (S3, "s3-lx-0008", "runs/agent-s3-v4"),
]
for sets, pid, run in WANT:
    it = sets.get(pid)
    print("=" * 100)
    print(f"### {pid}  ({run})  scenario={it.get('scenario') if it else 'NOT IN THIS SET'}")
    if not it:
        continue
    mat = it["input"]["documents"][0]["text"] if it["input"].get("documents") else ""
    print("--- query:", (it.get("query") or "")[:200])
    print("--- material(%d):" % len(mat), mat[:700].replace("\n", " / "))
    print("--- gold:", str(it["expected"].get("gold_answer"))[:300])
    p = D / run / pid / "output.md"
    if p.exists():
        out = p.read_text(encoding="utf-8").strip()
        print("--- output(%d):" % len(out), out[:900].replace("\n", " / "))
    else:
        print("--- output MISSING")
