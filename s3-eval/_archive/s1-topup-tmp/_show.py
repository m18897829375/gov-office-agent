# -*- coding: utf-8 -*-
"""临时：按索引打印候选详情。"""
import json
import sys

sys.stdout.reconfigure(encoding="utf-8")
from s1_util import DIR  # noqa: E402

cands = json.loads((DIR / "_s1_topup_candidates.json").read_text(encoding="utf-8"))
for a in sys.argv[1:]:
    i = int(a)
    c = cands[i]
    print(f"--- [{i}] {c['origin']} | {c['url']}")
    print(f"Q: {c['question']}")
    print(f"pub={c['pubdate']} org={c['org']} title={c['title']}")
    print(f"A({len(c['answer'])}): {c['answer']}")
    print()
