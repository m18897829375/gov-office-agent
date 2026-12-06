import json,sys,collections
sys.stdout.reconfigure(encoding="utf-8")
def load(p):
    return [json.loads(l) for l in open(p,encoding="utf-8") if l.strip()]
for f in ["s3-eval-set-v1.jsonl","s3-eval-set-v2.jsonl"]:
    rows=load(f)
    print(f"== {f}: {len(rows)} 条 ==")
    print("  real_level:",dict(collections.Counter(r.get("real_level") for r in rows)))
    print("  origin:",dict(collections.Counter(r.get("origin") for r in rows)))
    src=collections.Counter()
    for r in rows:
        for d in r.get("input",{}).get("documents",[]):
            src[d.get("source")]+=1
    print("  input.source:",dict(src))
    no_url=sum(1 for r in rows if not (r.get("provenance",{}).get("input_url") or r.get("provenance",{}).get("meeting_url")))
    print("  缺 provenance URL:",no_url)
    bad=[r["id"] for r in rows if any("synthetic" in str(d.get("source","")) for d in r.get("input",{}).get("documents",[]))]
    print("  含 synthetic 来源:",bad or "无")
reg=load("s3-regression-set.jsonl")
ids={r["id"] for r in reg}
main={r["id"] for r in load("s3-eval-set-v2.jsonl")}
print(f"\n== 回归集 {len(reg)} 行 / {len(ids)} 个样本，全部来自主集: {ids <= main}")
