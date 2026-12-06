# -*- coding: utf-8 -*-
import json
from pathlib import Path
from collections import Counter

S3 = Path(r"C:\Users\ASUS\Desktop\agent开发项目\s3-eval")
BASE = S3 / "_wp7_e198" / "eval-100" / "eval-100-set.jsonl"
V2 = S3 / "_wp10_gold" / "eval-100-set-v2.jsonl"
RAGGOLD = S3 / "s1-rag-gold.jsonl"
EVID = S3 / "_wp10_gold" / "citation-evidence.jsonl"
POST = S3 / "_wp7_e198" / "unanswerable.jsonl"


def jl(p):
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


base = {x["id"]: x for x in jl(BASE)}
v2 = {x["id"]: x for x in jl(V2)}
rg = jl(RAGGOLD)
ev = jl(EVID)

five = ["s1-prop-0002", "s1-prop-0010", "s1-real-0006", "s1-real-0013", "s1-real-0014"]
for i in five:
    b = base[i]
    g = v2[i]
    print("=" * 100)
    print(i, "| output_type:", b["expected"].get("output_type"),
          "| real_level:", b.get("real_level"), "| role:", b.get("role"))
    print("  base gold_answer:", (b["expected"].get("gold_answer") or "")[:160])
    print("  base req_cit    :", b["expected"].get("required_citations"))
    print("  base forbidden  :", (b["expected"].get("forbidden_claims") or [])[:2])
    print("  v2   gold_answer:", (g["expected"].get("gold_answer") or "")[:160])
    print("  v2   req_cit_v2 :", [c.get("cite") for c in g["required_citations_v2"]])
    print("  v2   tier       :", g["gold_tier_v2"])
    print("  same expected?  :", b["expected"] == g["expected"])
    print("  keys added      :", [k for k in g if k not in b])

print("\n\nrag gold coverage")
rg_ids = [x["query_id"] for x in rg]
print("rg n=", len(rg), "in base:", sum(1 for i in rg_ids if i in base))
print("answerability:", Counter(x.get("answerability") for x in rg))
print("grades:", Counter(tuple(sorted(g["grade"] for g in x["gold_docs"])) for x in rg))
print("notes nonempty:", sum(1 for x in rg if x.get("note")))
print("first 3:", json.dumps(rg[:3], ensure_ascii=False)[:600])

# does v2 doc_id differ from rag gold_docs?
diff, same, missing = [], 0, []
for x in rg:
    i = x["query_id"]
    old = [d["doc_id"] for d in x["gold_docs"]]
    new = [c.get("doc_id") for c in v2[i]["required_citations_v2"] if c.get("doc_id")]
    if not new:
        missing.append(i)
    elif old == new:
        same += 1
    else:
        diff.append((i, old, new))
print("rag gold doc_ids same as v2:", same, "diff:", len(diff), "v2 no doc_id:", len(missing))
for d in diff[:40]:
    print("  D", d)
print("no doc_id ids:", missing)
