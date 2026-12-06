# -*- coding: utf-8 -*-
"""只读分析：语料并入后有多少 needs_corpus_add 会变成 rebuilt（影响面关键数字）。"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

S3 = Path(r"C:\Users\ASUS\Desktop\agent开发项目\s3-eval")
sys.path.insert(0, str(S3 / "_wp11_merge"))
import mlib as M  # noqa: E402

V11 = S3 / "_wp11_merge" / "versions" / "s1-eval-set-v1.1.jsonl"
EVID = S3 / "_wp10_gold" / "citation-evidence.jsonl"
ADD = S3 / "_wp10_index" / "corpus-additions.jsonl"
CORP = S3 / "_cache" / "s1kb" / "corpus.jsonl"


def norm(s):
    s = (s or "").replace("《", "").replace("》", "")
    return re.sub(r"[\s\u00a0\u3000（）()〔〕\[\]【】，。、；：·\-—_/？?]+", "", s)


recs = M.read_jsonl(V11)
evid = M.read_jsonl(EVID)
adds = M.read_jsonl(ADD)
corpus = M.read_jsonl(CORP)
add_titles = {norm(a["title"]): a["doc_id"] for a in adds}
corp_titles = {norm(d["title"]): d["doc_id"] for d in corpus}
ev = {(e["id"], e["idx"]): e for e in evid}

needs_cites = 0
in_add = 0
in_corp = 0
unmatched = []
per_item = {}
for r in recs:
    for i, c in enumerate(r["required_citations_v2"], 1):
        if c.get("tier") != "needs_corpus_add":
            continue
        needs_cites += 1
        t = norm(c.get("file") or c.get("cite") or "")
        did = add_titles.get(t)
        if not did:
            # 允许包含关系
            for k, v in add_titles.items():
                if len(k) >= 12 and (k in t or t in k):
                    did = v
                    break
        if did:
            in_add += 1
        elif t in corp_titles:
            in_corp += 1
        else:
            unmatched.append((r["id"], i, (c.get("file") or "")[:40]))
        per_item.setdefault(r["id"], []).append("add" if did else ("corp" if t in corp_titles else "none"))

print("needs cites:", needs_cites, "在其45篇补语料里:", in_add, "已在原71篇:", in_corp,
      "仍无页:", len(unmatched))
print("unmatched sample:", unmatched[:8])

would_rebuilt = [i for i, v in per_item.items() if all(x in ("add", "corp") for x in v)]
print("并入后整条全 rebuilt 的条目数:", len(would_rebuilt))
tier_now = Counter(r["gold_tier_v2"] for r in recs)
print("当前 tier:", tier_now)
print("→ 并入后 rebuilt:", tier_now["rebuilt"] + len(would_rebuilt),
      " needs:", tier_now["needs_corpus_add"] - len(would_rebuilt))
print("ids:", would_rebuilt)
