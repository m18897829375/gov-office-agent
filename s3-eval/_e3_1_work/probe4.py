# -*- coding: utf-8 -*-
import json, os, sys
sys.stdout.reconfigure(encoding="utf-8")
B = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
W = os.path.join(B, "_e3_1_work")
V1D = os.path.join(W, "data")
V2D = os.path.join(B, "_e3e4_v2", "data")


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


v1 = json.load(open(os.path.join(W, "contexts_v1_remote.json"), encoding="utf-8"))
v2 = json.load(open(os.path.join(B, "_e3e4_v2", "contexts.snapshot.json"), encoding="utf-8"))
k1 = {(c["run"], c["id"]): ("v1", c) for c in v1}
k2 = {(c["run"], c["id"]): ("v2", c) for c in v2}
e0 = {(r["run"], r["id"]): r for r in (load(os.path.join(B, "results_e0.jsonl")) + load(os.path.join(B, "results_e0_v2.jsonl")))}
g = {(r["run"], r["id"]): r for r in (load(os.path.join(B, "eval-gold-verdicts.jsonl")) + load(os.path.join(B, "eval-gold-verdicts-v2.jsonl")))}

SMOKE = [("s1-v1", "s1-real-0006"), ("s1-v1", "s1-real-0019"), ("s1-v1", "s1-real-0065"),
         ("s1-v1", "s1-real-0072"), ("s2-v1.2", "s2-real-0049"), ("agent-s3-v4", "s3-lx-0005"),
         ("agent-s3-v4", "s3-cp-0002"), ("s4-v1", "s4-real-0007"), ("s4-v1", "s4-real-0020"),
         ("s5-v1", "s5-real-0003")]
for run, rid in SMOKE:
    tag, c = k1.get((run, rid)) or k2[(run, rid)]
    d = V1D if tag == "v1" else V2D
    p = os.path.join(d, run, rid + ".md")
    out = open(p, encoding="utf-8").read()
    print("=" * 100)
    print("### %s %s [%s] out_chars=%d" % (run, rid, tag, len(out)))
    print("QUERY:", (c["query"] or "").strip())
    print("CTX  :", (c["context_or_task"] or "").strip())
    print("MAT  :", repr(c["materials_text"])[:600] if c["materials_text"] else "(none)")
    print("GOLD :", json.dumps(g[(run, rid)], ensure_ascii=False)[:700])
    print("E0   :", json.dumps(e0[(run, rid)], ensure_ascii=False)[:1500])
    print("---- OUTPUT ----")
    print(out[:2600])
