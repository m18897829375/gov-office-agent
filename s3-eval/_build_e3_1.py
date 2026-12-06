# -*- coding: utf-8 -*-
"""E3.1 构建 bundle：70 条 (run,id) 的 contexts + 输出语料。

来源：
  v1（E184，40 条）：contexts_v1_remote.json（arm_e3e4 快照）+ _e3_1_work/data（共享 data/）
  v2（E186，30 条）：_e3e4_v2/contexts.snapshot.json + _e3e4_v2/data
  gold：eval-gold-verdicts.jsonl + eval-gold-verdicts-v2.jsonl
  E0：results_e0.jsonl + results_e0_v2.jsonl
  S4 错处清单 / S5 金标字段：s4-eval-set-v1.jsonl / s5-eval-set-v1.jsonl
  E3 旧判定：_e3_1_work/e3_v1.jsonl + _e3e4_v2/results_e3.jsonl

输出：_e3_1_bundle/{contexts.snapshot.json, data/<run>/<id>.md, manifest.json, md5.txt}
"""
import hashlib
import json
import os
import shutil
import sys

sys.stdout.reconfigure(encoding="utf-8")
B = os.path.dirname(os.path.abspath(__file__))
W = os.path.join(B, "_e3_1_work")
OUT = os.path.join(B, "_e3_1_bundle")
OUTDATA = os.path.join(OUT, "data")


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


v1 = json.load(open(os.path.join(W, "contexts_v1_remote.json"), encoding="utf-8"))
v2 = json.load(open(os.path.join(B, "_e3e4_v2", "contexts.snapshot.json"), encoding="utf-8"))
gold = {(r["run"], r["id"]): r for r in load(os.path.join(B, "eval-gold-verdicts.jsonl"))
        + load(os.path.join(B, "eval-gold-verdicts-v2.jsonl"))}
e0 = {(r["run"], r["id"]): r for r in load(os.path.join(B, "results_e0.jsonl"))
      + load(os.path.join(B, "results_e0_v2.jsonl"))}
e3old = {}
for r in load(os.path.join(W, "e3_v1.jsonl")) + load(os.path.join(B, "_e3e4_v2", "results_e3.jsonl")):
    e3old.setdefault((r["run"], r["id"]), []).append(
        {"run_no": r["run_no"], "overall": r.get("overall"), "fabrication": r.get("fabrication")})

s4set = {r["id"]: r for r in load(os.path.join(B, "s4-eval-set-v1.jsonl"))}
s5set = {r["id"]: r for r in load(os.path.join(B, "s5-eval-set-v1.jsonl"))}

# 数据源目录
V1D = os.path.join(W, "data")
V2D = os.path.join(B, "_e3e4_v2", "data")

E0_KEEP = {
    "s1": ["r_fact", "viol_n", "ghost", "refusal_correct", "num", "forbidden_status",
           "forbidden_violation_rules", "forbidden_counts", "ghost_citations", "r_num_traceable"],
    "s2": ["r_pcode_fabricated", "ghost_citations", "title_body_mismatch", "hard_check_pass",
           "r_elem", "r_num", "r_basis_cite", "num_bad_n", "time_travel", "sign_year", "r_cite"],
    "s3": ["r5_ghost_orgs", "r5b_generic_loss", "accountability_fail", "r10_deadline_ghost",
           "tense_flip_n", "tense_flip_types", "semantic_misbind", "r7_gold_coverage",
           "r8_num_traceable", "transcribe_suspect", "out_chars"],
    "s4": ["r_recall", "r_recall_wrong", "fp_entries", "tp_entries", "detected", "wrong_hit",
           "correct_hit", "type_hit", "r_precision", "r_correction", "n_entries"],
    "s5": ["item_exact", "field_acc", "n_field_correct", "fields_gold_n",
           "null_hallucinated_fields", "null_missing_fields", "json_parse_ok"],
}
E0_SCALAR_GATE = {"s1": ["r_forbidden_compliant"], "s2": ["r_pcode_fabricated"],
                  "s3": ["r5b_generic_loss"], "s4": [], "s5": []}


def e0_brief(r, scen):
    det = r.get("detail") or {}
    gates = det.get("gates") or {}
    out = {}
    for k in E0_KEEP.get(scen, []):
        if k in det and det[k] not in (None, [], {}, ""):
            out[k] = det[k]
    for k in E0_SCALAR_GATE.get(scen, []):
        if k in gates:
            out[k] = gates[k]
    if "trigger_fields" in det and det["trigger_fields"]:
        out["trigger_fields"] = det["trigger_fields"]
    return {"overall": r.get("overall"), "fabrication": r.get("fabrication"), "faithfulness": r.get("faithfulness"), "detail": out}


def scenario_of(rid):
    return rid.split("-")[0]


ctxs, manifest, missing = [], [], []
# 数据缺陷标注（lead 裁决 7）：S2 任务单要求“引用给定材料”，但 runner 未提供 materials
DATA_FLAGS = {
    ("s2-v1.2", "s2-real-0049"): "task_material_inconsistency",
    ("s2-v1.2", "s2-real-0050"): "task_material_inconsistency",
    ("s2-v1.2", "s2-real-0051"): "task_material_inconsistency",
}
if os.path.isdir(OUTDATA):
    shutil.rmtree(OUTDATA)
os.makedirs(OUTDATA, exist_ok=True)

for src, rows, ddir in (("v1", v1, V1D), ("v2", v2, V2D)):
    for c in rows:
        rid, run = c["id"], c["run"]
        key = (run, rid)
        g = gold.get(key)
        if g is None:
            missing.append(("no_gold", src, run, rid))
            continue
        scen = g["scenario"]
        sp = os.path.join(ddir, run, rid + ".md")
        if not os.path.isfile(sp):
            missing.append(("no_output", src, run, rid, sp))
            continue
        text = open(sp, encoding="utf-8").read()
        dst = os.path.join(OUTDATA, run, rid + ".md")
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with open(dst, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)

        rec = {
            "id": rid, "run": run, "scenario": scen, "src": src,
            "query": c.get("query") or "",
            "context_or_task": c.get("context_or_task") or "",
            "materials_text": c.get("materials_text") or "",
            "has_material": bool((c.get("materials_text") or "").strip()),
            "gold_answer": c.get("gold"),
            "gold_verdict": {"overall": g["overall"], "faithfulness": g["faithfulness"],
                             "structure": g["structure"], "citation": g["citation"],
                             "fabrication": g["fabrication"], "evidence": g["evidence"]},
            "e0": e0_brief(e0.get(key) or {}, scen),
            "e3_old": e3old.get(key, []),
            "data_flag": DATA_FLAGS.get(key),
        }
        if scen == "s4":
            exp = (s4set.get(rid) or {}).get("expected") or {}
            rec["gold_errors"] = [{
                "wrong": exp.get("gold_wrong") or "",
                "correct": exp.get("gold_correct") or "",
                "type": exp.get("error_type") or "",
                "type_official": exp.get("error_type_official") or "",
                "note": exp.get("gold_answer") or "",
            }]
        if scen == "s5":
            exp = (s5set.get(rid) or {}).get("expected") or {}
            ga = exp.get("gold_answer")
            try:
                fields = json.loads(ga) if isinstance(ga, str) else (ga or {})
            except Exception:
                fields = {}
            rec["gold_fields"] = fields
            rec["required_fields"] = exp.get("required_fields") or list(fields.keys())
        ctxs.append(rec)
        manifest.append({"run": run, "id": rid, "scenario": scen, "src": src,
                         "bytes": len(text.encode("utf-8")), "md5": md5(dst),
                         "material_chars": len(rec["materials_text"]), "has_material": rec["has_material"]})

with open(os.path.join(OUT, "contexts.snapshot.json"), "w", encoding="utf-8", newline="\n") as f:
    json.dump(ctxs, f, ensure_ascii=False, indent=1)
with open(os.path.join(OUT, "manifest.json"), "w", encoding="utf-8", newline="\n") as f:
    json.dump(manifest, f, ensure_ascii=False, indent=1)
with open(os.path.join(OUT, "md5.txt"), "w", encoding="utf-8", newline="\n") as f:
    f.write("%s  contexts.snapshot.json\n" % md5(os.path.join(OUT, "contexts.snapshot.json")))
    for m in manifest:
        f.write("%s  data/%s/%s.md\n" % (m["md5"], m["run"], m["id"]))

from collections import Counter
print("contexts=%d data=%d missing=%s" % (len(ctxs), len(manifest), missing))
print("per_run=%s" % dict(Counter(c["run"] for c in ctxs)))
print("per_scen=%s" % dict(Counter(c["scenario"] for c in ctxs)))
print("no_material=%d" % sum(not c["has_material"] for c in ctxs))
print("no_material_items=%s" % [(c["run"], c["id"]) for c in ctxs if not c["has_material"]])
print("ctx_md5=%s size=%d" % (md5(os.path.join(OUT, "contexts.snapshot.json")),
                              os.path.getsize(os.path.join(OUT, "contexts.snapshot.json"))))
print("total_out_bytes=%d" % sum(m["bytes"] for m in manifest))
for s in ("s1", "s2", "s3", "s4", "s5"):
    print(s, "gold_overall=%s" % dict(Counter(c["gold_verdict"]["overall"] for c in ctxs if c["scenario"] == s)),
          "e0_overall=%s" % dict(Counter((c["e0"] or {}).get("overall") for c in ctxs if c["scenario"] == s)))
