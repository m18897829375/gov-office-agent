# -*- coding: utf-8 -*-
"""调试 mutation 的 4 个 False：打印每条用例的实际中间量。"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
D = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(D))
import score_agent_eval_v5 as v5


def load(name):
    return {x["id"]: x for x in (json.loads(l) for l in
            (D / name).read_text(encoding="utf-8").splitlines() if l.strip())}


S1, S2, S3 = load("s1-eval-set-v1.jsonl"), load("s2-eval-set-v1.2.jsonl"), load("s3-eval-set-v2.jsonl")


def get(items, pid, run):
    it = items[pid]
    docs = it["input"].get("documents") or []
    p = D / run / pid / "output.md"
    return (p.read_text(encoding="utf-8").strip(), it["expected"]["gold_answer"],
            docs[0]["text"] if docs else "", it)


out, gold, mat, it = get(S1, "s1-real-0034", "runs/s1-v1")
s = v5.score_one_v5(out, gold, mat, required=it["expected"].get("required_elements"))
print("M1", "len", len(out), "r8", s["r8_num_traceable"], "ghost", s["r5_ghost_orgs"],
      "is_refusal", s["is_refusal"], "ok", s["refusal_ok"], "omission", s["omission_missing"])
print("   legal", s["legal_facts"], s["legal_whitelisted"], s["legal_unsourced"])

print("M2 docnos out", v5.docnos(out := get(S2, "s2-real-0003", "runs/s2-v1.2")[0]))
print("   material docnos", v5.docnos(get(S2, "s2-real-0003", "runs/s2-v1.2")[2]))
out2, gold2, mat2, it2 = get(S2, "s2-real-0003", "runs/s2-v1.2")
print("   ghost", v5.docno_ghosts(out2, mat2, gold2))
raw = {m.group(0) for m in v5.DOCNO.finditer(out2)}
print("   literal-in-mat:", {r: (r in mat2) for r in raw})

out3, gold3, mat3, it3 = get(S3, "s3-dc-0032", "runs/agent-s3-v4")
s3 = v5.score_one_v5(out3, gold3, mat3, meta={"run_class": "ok"})
print("M3 cov", s3["gram4_material_cov"], "len_ratio", s3["len_ratio"],
      "transcribe", s3["transcribe_suspect"], "v4ts", s3["transcribe_suspect_v4"], "chars", s3["out_chars"])

out4, gold4, mat4, it4 = get(S1, "s1-real-0001", "runs/s1-v1")
print("M4 legal", v5.legal_scan(out4, mat4, gold4))

out5, gold5, mat5, it5 = get(S2, "s2-real-0005", "runs/s2-v1.2")
print("M5 era", v5.era_mismatches(out5, mat5))
print("   plan hits out", [m.group(0) for m in v5.PLAN_HEAD.finditer(v5._flat(out5))])
print("   plan hits mat", [m.group(0) for m in v5.PLAN_HEAD.finditer(v5._flat(mat5))])
print("   out head", v5._flat(out5)[:160])

out6, gold6, mat6, it6 = get(S3, "s3-lx-0008", "runs/agent-s3-v4")
s6 = v5.score_one_v5(out6, gold6, mat6, meta={})
print("M6", s6["action_count"], s6["material_req_marks"], s6["action_unsupported"])
print("   mat req marks", v5.REQ_MARK.findall(mat6)[:10], v5.REQ_STRONG.findall(mat6)[:10])
