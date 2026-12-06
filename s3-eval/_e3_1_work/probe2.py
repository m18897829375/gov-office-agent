# -*- coding: utf-8 -*-
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8")
B = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = os.path.join(B, "_e3_1_work")


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


v1 = json.load(open(os.path.join(W, "contexts_v1_remote.json"), encoding="utf-8"))
v2 = json.load(open(os.path.join(B, "_e3e4_v2", "contexts.snapshot.json"), encoding="utf-8"))
g1 = load(os.path.join(B, "eval-gold-verdicts.jsonl"))
g2 = load(os.path.join(B, "eval-gold-verdicts-v2.jsonl"))

print("--- gold field keys per scenario ---")
seen = set()
for g in g1 + g2:
    if g["scenario"] not in seen:
        seen.add(g["scenario"])
        print(g["scenario"], sorted(g.keys()))
print()
for g in g1 + g2:
    if g["scenario"] == "s3":
        print("S3 gold sample", g["run"], g["id"], json.dumps(g, ensure_ascii=False)[:500])
        break
for g in g1 + g2:
    if g["scenario"] == "s4":
        print("S4 gold sample", g["run"], g["id"], json.dumps(g, ensure_ascii=False)[:400])
        break
for g in g1 + g2:
    if g["scenario"] == "s5":
        print("S5 gold sample", g["run"], g["id"], json.dumps(g, ensure_ascii=False)[:400])
        break

print("\n--- ctx gold content per scenario ---")
for tag, ctxs in (("v1", v1), ("v2", v2)):
    byscen = {}
    for c in ctxs:
        rid = c["id"]
        scen = "s1" if rid.startswith("s1") else "s2" if rid.startswith("s2") else "s3" if rid.startswith("s3") else "s4" if rid.startswith("s4") else "s5"
        byscen.setdefault(scen, c)
    for s, c in byscen.items():
        print(tag, s, c["run"], c["id"], "gold=", json.dumps(c["gold"], ensure_ascii=False)[:400])
        print("   query=", repr(c["query"])[:200])
        print("   ctx  =", repr(c["context_or_task"])[:200])

print("\n--- E3 old results for smoke ---")
SMOKE = [("s1-v1", "s1-real-0006"), ("s1-v1", "s1-real-0019"), ("s1-v1", "s1-real-0065"),
         ("s1-v1", "s1-real-0072"), ("s2-v1.2", "s2-real-0049"), ("agent-s3-v4", "s3-lx-0005"),
         ("agent-s3-v4", "s3-cp-0002"), ("s4-v1", "s4-real-0007"), ("s4-v1", "s4-real-0020"),
         ("s5-v1", "s5-real-0003")]
old = load(os.path.join(W, "e3_v1.jsonl")) if os.path.exists(os.path.join(W, "e3_v1.jsonl")) else []
old += load(os.path.join(B, "_e3e4_v2", "results_e3.jsonl"))
print("old rows=", len(old))
oldm = {}
for r in old:
    oldm.setdefault((r["run"], r["id"]), []).append(r)
for run, rid in SMOKE:
    for r in oldm.get((run, rid), []):
        print("%-14s run%d %s %s fab=%s" % (rid, r["run_no"], r.get("overall"), r.get("faithfulness"), r.get("fabrication")))
