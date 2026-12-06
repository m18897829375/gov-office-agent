# -*- coding: utf-8 -*-
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8")
B = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # s3-eval
W = os.path.join(B, "_e3_1_work")


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


v1 = json.load(open(os.path.join(W, "contexts_v1_remote.json"), encoding="utf-8"))
v2 = json.load(open(os.path.join(B, "_e3e4_v2", "contexts.snapshot.json"), encoding="utf-8"))
print("v1 n=%d v2 n=%d" % (len(v1), len(v2)))
print("v1 keys:", sorted(v1[0].keys()))
print("v2 keys:", sorted(v2[0].keys()))

g1 = load(os.path.join(B, "eval-gold-verdicts.jsonl"))
g2 = load(os.path.join(B, "eval-gold-verdicts-v2.jsonl"))
print("gold v1=%d v2=%d total=%d" % (len(g1), len(g2), len(g1) + len(g2)))

k1 = {(r["run"], r["id"]) for r in v1}
k2 = {(r["run"], r["id"]) for r in v2}
gk1 = {(r["run"], r["id"]) for r in g1}
gk2 = {(r["run"], r["id"]) for r in g2}
print("v1 ctx vs gold1: missing_ctx=%s missing_gold=%s" % (sorted(gk1 - k1), sorted(k1 - gk1)))
print("v2 ctx vs gold2: missing_ctx=%s missing_gold=%s" % (sorted(gk2 - k2), sorted(k2 - gk2)))
print("overlap v1/v2 keys:", sorted(k1 & k2))
print("scenarios v1:", sorted({x.get("scenario") for x in v1}), "v2:", sorted({x.get("scenario") for x in v2}))

e0 = load(os.path.join(B, "results_e0.jsonl")) + load(os.path.join(B, "results_e0_v2.jsonl"))
print("e0 rows=%d keys=%s" % (len(e0), sorted(e0[0].keys())))
ek = {(r["run"], r["id"]) for r in e0}
print("e0 vs gold1: missing=%s" % sorted(gk1 - ek))
print("e0 vs gold2: missing=%s" % sorted(gk2 - ek))

SMOKE = [("s1-v1", "s1-real-0006"), ("s1-v1", "s1-real-0019"), ("s1-v1", "s1-real-0065"),
         ("s1-v1", "s1-real-0072"), ("s2-v1.2", "s2-real-0049"), ("agent-s3-v4", "s3-lx-0005"),
         ("agent-s3-v4", "s3-cp-0002"), ("s4-v1", "s4-real-0007"), ("s4-v1", "s4-real-0020"),
         ("s5-v1", "s5-real-0003")]
allc = {("v1", r["run"], r["id"]): r for r in v1}
allc.update({("v2", r["run"], r["id"]): r for r in v2})
e0m = {(r["run"], r["id"]): r for r in e0}
g1m = {(r["run"], r["id"]): r for r in g1}
g2m = {(r["run"], r["id"]): r for r in g2}
print("\n--- smoke ---")
for run, rid in SMOKE:
    src = "v1" if (run, rid) in k1 else "v2"
    c = allc.get((src, run, rid))
    g = g1m.get((run, rid)) or g2m.get((run, rid))
    e = e0m.get((run, rid))
    print("%-16s %-14s src=%s mat=%d q=%d ctx=%d gold=%s" % (
        run, rid, src, len((c or {}).get("materials_text") or ""),
        len((c or {}).get("query") or ""), len((c or {}).get("context_or_task") or ""),
        repr((g or {}).get("overall"))))
    print("   gold fab=%r scen=%r" % ((g or {}).get("fabrication"), (g or {}).get("scenario")))
    print("   e0 overall=%r fab=%r detail=%s" % ((e or {}).get("overall"), (e or {}).get("fabrication"),
                                                 json.dumps((e or {}).get("detail"), ensure_ascii=False)[:400]))
    print("   ctx keys:", sorted((c or {}).keys()))

# output files present?
for tag, root in (("v1", os.path.join(W, "data_v1")), ("v2", os.path.join(B, "_e3e4_v2", "data"))):
    pass
