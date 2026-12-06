# -*- coding: utf-8 -*-
"""Build the 30-item v2 contexts + output corpus for arm E3/E4 rerun.

Rules (frozen to E184 _e3e4 where applicable):
  S1/S2/S3 : materials = documents[*] "【材料i】title\\ntext" joined by blank line;
             gold = expected minus output_type; ctx = input.context + "\\n（输出形态：X）"
  S4       : materials = documents (+ notice line); gold = gold_correct
  S5       : materials = documents; gold = gold_answer (JSON string)
Outputs: runs/<run>/<id>/output.md; S5 has output.json -> <id>.md (pretty JSON of fields).
"""
import hashlib
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
BASE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(BASE, "_e3e4_v2")
DATA_DIR = os.path.join(OUT_DIR, "data")
RUNS = os.path.join(BASE, "runs")

SET_FILE = {
    "s1-v1": "s1-eval-set-v1.jsonl",
    "s2-v1.2": "s2-eval-set-v1.2.jsonl",
    "agent-s3-v4": "s3-eval-set-v2.jsonl",
    "s4-v1": "s4-eval-set-v1.jsonl",
    "s5-v1": "s5-eval-set-v1.jsonl",
}


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def md5s(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


gold = load(os.path.join(BASE, "eval-gold-verdicts-v2.jsonl"))
sets = {}
for run, fn in SET_FILE.items():
    sets[run] = {r["id"]: r for r in load(os.path.join(BASE, fn))}

ctxs, manifest, problems = [], [], []
for g in gold:
    rid, run, scen = g["id"], g["run"], g["scenario"]
    rec = sets.get(run, {}).get(rid)
    if rec is None:
        problems.append(("no_record", run, rid))
        continue
    inp, exp = rec.get("input") or {}, rec.get("expected") or {}
    docs = [d for d in (inp.get("documents") or []) if isinstance(d, dict)]

    mats = []
    for i, d in enumerate(docs, 1):
        t = (d.get("text") or "").strip()
        if not t:
            continue
        title = (d.get("title") or "").strip()
        mats.append("【材料%d】%s\n%s" % (i, title, t))
    materials = "\n\n".join(mats)

    if scen == "s4":
        notice = (inp.get("notice") or "").strip()
        if notice:
            materials = materials + ("\n\n【通报名称】" + notice if materials else "【通报名称】" + notice)
        gold_val = exp.get("gold_correct", "")
    elif scen == "s5":
        gold_val = exp.get("gold_answer", "")
    else:
        gold_val = {k: v for k, v in exp.items() if k != "output_type"}

    c = (inp.get("context") or "").strip()
    ctx_task = (c + "\n" if c else "") + "（输出形态：%s）" % (exp.get("output_type") or "")

    ctxs.append({
        "id": rid,
        "run": run,
        "query": rec.get("query", ""),
        "context_or_task": ctx_task,
        "materials_text": materials,
        "gold": gold_val,
    })

    # --- output text ---
    dst = os.path.join(DATA_DIR, run, rid + ".md")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if scen == "s5":
        o = json.load(open(os.path.join(RUNS, run, rid, "output.json"), encoding="utf-8"))
        text = json.dumps(o.get("fields") or {}, ensure_ascii=False, indent=2) + "\n"
        src_kind = "output.json/fields"
    else:
        src = os.path.join(RUNS, run, rid, "output.md")
        if not os.path.isfile(src):
            problems.append(("no_output", run, rid))
            continue
        text = open(src, encoding="utf-8").read()
        src_kind = "output.md"
    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    manifest.append({
        "run": run, "id": rid, "scenario": scen, "src": src_kind,
        "file": "%s/%s.md" % (run, rid), "bytes": len(text.encode("utf-8")),
        "md5": md5s(dst), "has_material": bool(materials.strip()),
        "material_chars": len(materials), "n_docs": len(docs),
        "gold_type": type(gold_val).__name__,
    })

with open(os.path.join(OUT_DIR, "contexts.snapshot.json"), "w", encoding="utf-8", newline="\n") as f:
    json.dump(ctxs, f, ensure_ascii=False, indent=1)
with open(os.path.join(OUT_DIR, "manifest_local.json"), "w", encoding="utf-8") as f:
    json.dump(manifest, f, ensure_ascii=False, indent=1)

with open(os.path.join(OUT_DIR, "md5_local.txt"), "w", encoding="utf-8", newline="\n") as f:
    f.write("%s  contexts.snapshot.json\n" % md5s(os.path.join(OUT_DIR, "contexts.snapshot.json")))
    for m in manifest:
        f.write("%s  data/%s\n" % (m["md5"], m["file"]))

from collections import Counter
print("contexts=%d files=%d problems=%s" % (len(ctxs), len(manifest), problems))
print("per_run=%s" % dict(Counter(m["run"] for m in manifest)))
print("with_material=%d without=%d" % (sum(m["has_material"] for m in manifest),
                                       sum(not m["has_material"] for m in manifest)))
print("no_mat_items=%s" % [(m["run"], m["id"]) for m in manifest if not m["has_material"]])
print("material_chars total=%d max=%d" % (sum(m["material_chars"] for m in manifest),
                                          max(m["material_chars"] for m in manifest)))
print("ctx_md5=%s" % md5s(os.path.join(OUT_DIR, "contexts.snapshot.json")))
for m in manifest:
    print("  %-12s %-14s %6d B  %s" % (m["run"], m["id"], m["bytes"], m["md5"]))
