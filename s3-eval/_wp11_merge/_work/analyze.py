# -*- coding: utf-8 -*-
"""只读分析：v2 金标 / base 集 / 语料追加 的差异面（不写任何正式产物）。"""
import json
import re
from collections import Counter
from pathlib import Path

S3 = Path(r"C:\Users\ASUS\Desktop\agent开发项目\s3-eval")
BASE = S3 / "_wp7_e198" / "eval-100" / "eval-100-set.jsonl"
V2 = S3 / "_wp10_gold" / "eval-100-set-v2.jsonl"
ADD = S3 / "_wp10_index" / "corpus-additions.jsonl"
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
RAGGOLD = S3 / "s1-rag-gold.jsonl"
EVID = S3 / "_wp10_gold" / "citation-evidence.jsonl"


def jl(p):
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


base = jl(BASE)
v2 = jl(V2)
ev = jl(EVID)
adds = jl(ADD)
corpus = jl(CORPUS)
rg = jl(RAGGOLD)

print("base", len(base), "v2", len(v2), "evid", len(ev), "adds", len(adds),
      "corpus", len(corpus), "raggold", len(rg))
print("base ids == v2 ids:", [x["id"] for x in base] == [x["id"] for x in v2])

print("tier:", Counter(x["gold_tier_v2"] for x in v2))
print("cite tier:", Counter(e["tier"] for e in ev))
print("page_substitute:", sum(1 for e in ev if e.get("page_substitute")))
print("items with >=1 page_substitute:",
      len({e["id"] for e in ev if e.get("page_substitute")}))
print("article_switch:", sum(1 for e in ev if e.get("article_how") == "article_switch"))
for e in ev:
    if e.get("article_how") == "article_switch":
        print("  SWITCH", e["id"], e["idx"], "want", e.get("want_article"), "->",
              e.get("article"), "|", (e.get("note") or "")[:60])
print("cite how:", Counter(e.get("article_how") for e in ev))
print("needs doc_id none:", sum(1 for e in ev if e["tier"] == "needs_corpus_add" and not e.get("doc_id")))
print("unanswerable cites:", [e["id"] for e in ev if e["tier"] == "unanswerable_by_corpus"])

# required_citations 变化面
changed = []
for b, g in zip(base, v2):
    old = b["expected"]["required_citations"]
    new = g["required_citations_v2"]
    o = [x for x in old]
    n = [x["cite"] for x in new]
    if o != n:
        changed.append((b["id"], o, n))
print("required_citations text changed items:", len(changed))
print("unchanged:", len(base) - len(changed))
for c in changed[:200]:
    print("  CH", c[0], "|", c[1], "->", c[2])

# refusal ids
ref = [x["id"] for x in base if (x["expected"].get("output_type") or "").startswith("refusal")
       or "无法" in (x["expected"].get("gold_answer") or "")
       or x.get("role") == "refusal"]
print("manifest refusal-ish:", ref)
