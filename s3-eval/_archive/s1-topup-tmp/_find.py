# -*- coding: utf-8 -*-
"""临时：按关键词在候选里查找并打印。"""
import json
import sys

sys.stdout.reconfigure(encoding="utf-8")
from s1_util import DIR  # noqa: E402

cands = json.loads((DIR / "_s1_topup_candidates.json").read_text(encoding="utf-8"))
key = sys.argv[1]
origin = sys.argv[2] if len(sys.argv) > 2 else ""
for i, c in enumerate(cands):
    if key not in c["question"] or (origin and origin not in c["origin"]):
        continue
    print(f"--- [{i}] {c['origin']} | {c['url']}")
    print(f"Q: {c['question']}")
    print(f"pub={c['pubdate']} org={c['org']} title={c['title']}")
    print(f"A({len(c['answer'])}): {c['answer']}")
