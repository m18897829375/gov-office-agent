# -*- coding: utf-8 -*-
import json
from pathlib import Path

S3 = Path(r"C:\Users\ASUS\Desktop\agent开发项目\s3-eval")
FORMAL = S3 / "s1-eval-set-v1.jsonl"
BASE = S3 / "_wp7_e198" / "eval-100" / "eval-100-set.jsonl"


def jl(p):
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


formal = jl(FORMAL)
base = {x["id"]: x for x in jl(BASE)}
fm = {x["id"]: x for x in formal}
print("formal n=", len(formal), "base n=", len(base))
print("formal ids sample:", list(fm)[:5])
print("base ids subset of formal:", all(i in fm for i in base), len([i for i in base if i in fm]))

five = ["s1-prop-0002", "s1-prop-0010", "s1-real-0006", "s1-real-0013", "s1-real-0014"]
for i in five:
    f = fm.get(i)
    if not f:
        print(i, "NOT IN FORMAL"); continue
    print("=" * 90)
    print(i, "formal output_type:", f["expected"].get("output_type"))
    print("  formal keys:", list(f.keys()))
    print("  formal expected:", json.dumps(f["expected"], ensure_ascii=False)[:400])
    print("  base   expected:", json.dumps(base[i]["expected"], ensure_ascii=False)[:400])
    print("  diff expected:", f["expected"] != base[i]["expected"])

# what does a refusal item look like in the formal set?
print("\n=== formal refusal examples ===")
n = 0
for x in formal:
    if "refus" in json.dumps(x.get("expected", {}), ensure_ascii=False) or \
       "无法" in (x.get("expected", {}).get("gold_answer") or "")[:40] or \
       x.get("expected", {}).get("output_type") == "refusal":
        print(x["id"], "|", x["expected"].get("output_type"), "|",
              (x["expected"].get("gold_answer") or "")[:60])
        n += 1
        if n > 12:
            break
from collections import Counter
print("\nformal output_type:", Counter(x["expected"].get("output_type") for x in formal))
