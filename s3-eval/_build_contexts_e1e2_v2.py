# -*- coding: utf-8 -*-
"""Build contexts_v2.json + flat data tree for the 30-item v2 set (arms E1/E2).

Frozen E184 rules, only the data differs:
  S1 / S2 : materials = input.documents[*].text (usually none), gold = expected.gold_answer
  S3      : s3-eval-set-v2.jsonl, materials = input.documents[*].text, gold = expected.gold_answer
  S4 (new): materials = input.documents[*].text + notice,            gold = expected.gold_correct
  S5 (new): materials = input.documents[*].text,                    gold = expected.gold_answer

Row keys are identical to E184 contexts.json so run_e1.py / run_e2.py stay byte-identical:
  {id, run, scenario, sub_scenario, query, context_or_task, materials_text, gold,
   n_docs, material_chars, has_material, verdict_overall}

Data tree (what run_e1/run_e2 read):  data/<run>/<id>.md, verbatim output of the run.
S5 ships output.json -> rendered to text (<id>.md) and the raw json kept as <id>.raw.json.
"""
import json
import os
import shutil
import sys

sys.stdout.reconfigure(encoding="utf-8")
BASE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(BASE, "arm_e1e2_v2")
DATA = os.path.join(OUT, "data")

GOLD = os.path.join(BASE, "eval-gold-verdicts-v2.jsonl")
SETS = {
    "s1-v1": "s1-eval-set-v1.jsonl",
    "s2-v1.2": "s2-eval-set-v1.2.jsonl",
    "s3": "s3-eval-set-v2.jsonl",
    "s4": "s4-eval-set-v1.jsonl",
    "s5": "s5-eval-set-v1.jsonl",
}
# gold run -> eval-set key
RUN2SET = {
    "s1-v1": "s1-v1",
    "s2-v1.2": "s2-v1.2",
    "s2-v1": "s2-v1.2",
    "s2-v1.1": "s2-v1.2",
    "agent-s3-v1": "s3",
    "agent-s3-v2": "s3",
    "agent-s3-v3": "s3",
    "agent-s3-v4": "s3",
    "s4-v1": "s4",
    "s5-v1": "s5",
}


def load_jsonl(p):
    with open(p, "r", encoding="utf-8") as fh:
        return [json.loads(x) for x in fh if x.strip()]


def docs_text(inp):
    mats = []
    for d in (inp.get("documents") or []):
        if isinstance(d, dict):
            t = (d.get("text") or "").strip()
            if t:
                mats.append(t)
    return mats


def render_s5(obj):
    """Structured JSON answer rendered as plain text for the text-based metrics."""
    lines = ["（结构化抽取结果，按文本评测）"]
    fields = obj.get("fields") or {}
    for k, v in fields.items():
        if v is None or (isinstance(v, str) and not v.strip()):
            v = "（空）"
        lines.append("%s：%s" % (k, v))
    notes = (obj.get("notes") or "").strip()
    if notes:
        lines.append("说明：" + notes)
    return "\n".join(lines) + "\n"


gold_rows = load_jsonl(GOLD)
idx = {}
for k, fn in SETS.items():
    rows = load_jsonl(os.path.join(BASE, fn))
    idx[k] = {r["id"]: r for r in rows}
    print("set %-8s %-24s rows=%d" % (k, fn, len(idx[k])))

if os.path.isdir(OUT):
    shutil.rmtree(OUT)
os.makedirs(DATA, exist_ok=True)

ctx, missing_src, missing_out, s5_rendered = [], [], [], []
for g in gold_rows:
    rid, run, scen = g["id"], g["run"], g["scenario"]
    rec = (idx.get(RUN2SET.get(run, "")) or {}).get(rid)
    if rec is None:
        missing_src.append((run, rid))
        continue
    inp = rec.get("input") or {}
    exp = rec.get("expected") or {}
    mats = docs_text(inp)
    notice = (inp.get("notice") or "").strip()
    if scen == "s4" and notice:
        # notice is the 通报标题/口径, prepended as a material line
        mats = ["【差错通报】" + notice] + mats
    materials = "\n\n".join(mats)

    gold = ""
    if scen == "s4":
        gold = exp.get("gold_correct") or ""
    else:
        gold = exp.get("gold_answer") or ""
    if not isinstance(gold, str):
        gold = json.dumps(gold, ensure_ascii=False)

    ctx_txt = (inp.get("context") or "").strip()
    mk = inp.get("material_kind") or ""
    if mk:
        ctx_txt = (ctx_txt + "\n【材料类型】" + mk).strip()

    # ---- data tree ----
    sdir = os.path.join(DATA, run)
    os.makedirs(sdir, exist_ok=True)
    src_md = os.path.join(BASE, "runs", run, rid, "output.md")
    src_json = os.path.join(BASE, "runs", run, rid, "output.json")
    if os.path.exists(src_md):
        shutil.copyfile(src_md, os.path.join(sdir, rid + ".md"))
    elif os.path.exists(src_json):
        obj = json.load(open(src_json, encoding="utf-8"))
        txt = render_s5(obj)
        with open(os.path.join(sdir, rid + ".md"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(txt)
        shutil.copyfile(src_json, os.path.join(sdir, rid + ".raw.json"))
        s5_rendered.append((rid, len(txt)))
    else:
        missing_out.append((run, rid))
        continue

    ctx.append({
        "id": rid,
        "run": run,
        "scenario": scen,
        "sub_scenario": rec.get("sub_scenario", ""),
        "query": rec.get("query", ""),
        "context_or_task": ctx_txt,
        "materials_text": materials,
        "gold": gold,
        "n_docs": len(mats),
        "material_chars": len(materials),
        "has_material": bool(materials.strip()),
        "verdict_overall": g.get("overall"),
    })

op = os.path.join(OUT, "contexts_v2.json")
with open(op, "w", encoding="utf-8") as fh:
    json.dump(ctx, fh, ensure_ascii=False, indent=1)

from collections import Counter  # noqa: E402

print("built=%d missing_src=%d missing_out=%d" % (len(ctx), len(missing_src), len(missing_out)))
if missing_src:
    print("MISSING_SRC:", missing_src)
if missing_out:
    print("MISSING_OUT:", missing_out)
print("per_run=%s" % dict(Counter(r["run"] for r in ctx)))
print("per_scen=%s" % dict(Counter(r["scenario"] for r in ctx)))
print("with_material=%d without=%d" % (sum(r["has_material"] for r in ctx),
                                       sum(not r["has_material"] for r in ctx)))
print("no_material_by_scen=%s" % dict(Counter(r["scenario"] for r in ctx if not r["has_material"])))
print("empty_gold=%d" % sum(1 for r in ctx if not r["gold"].strip()))
print("material_chars total=%d max=%d" % (sum(r["material_chars"] for r in ctx),
                                          max(r["material_chars"] for r in ctx)))
print("s5_rendered=%s" % s5_rendered)
print("OUT=%s" % op)
