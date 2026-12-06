# -*- coding: utf-8 -*-
"""E0 臂：从存量评分结果提取 40 条定标条的判定（映射规则见文件头注释）。

映射规则（赛前固定）：
- S1 (agent-score-s1-v2.jsonl)：overall=不合格 若 r_forbidden_compliant==False 或 refusal_correct==False
    或 ghost_citations 非空 或 r_num_traceable<0.8；否则 合格。
  faithfulness = r_fact(>=0.5→pass) 的近似；fabrication = forbidden 违规类型归纳（无违规→none）。
- S2 (agent-score-s2-v1.1.jsonl)：overall=不合格 若 r_pcode_fabricated 或 ghost_citations 非空
    或 title_body_mismatch 或 hard_check_pass==False 或 r_elem<0.8；否则 合格。
- S3 (agent-score-v5.jsonl 按 run 映射组)：overall=不合格 若 r5_ghost_orgs 非空 或 r5b_generic_loss
    或 accountability_fail 或 out_chars==0 或 run_class not in (ok,unknown)；transcribe_suspect/编号崩坏→边界。
"""
import json, sys
sys.stdout.reconfigure(encoding="utf-8")

RUN2GROUP = {"agent-s3-v1": "a", "agent-s3-v2": "b", "agent-s3-v3": "c", "agent-s3-v4": "d",
             "s1-v1": "s1", "s2-v1": "s2v1", "s2-v1.1": "s2v11"}

def load(path):
    out = {}
    for l in open(path, encoding="utf-8"):
        o = json.loads(l)
        key = (o["id"], o.get("group"))
        out[key] = o
    return out

s1 = load("agent-score-s1-v2.jsonl")
s2v1 = load("agent-score-s2-v2.jsonl")
s2v11 = load("agent-score-s2-v1.1.jsonl")
s3 = load("agent-score-v5.jsonl")

gold = [json.loads(l) for l in open("eval-gold-verdicts.jsonl", encoding="utf-8") if l.strip()]
res = []
for g in gold:
    i, run = g["id"], g["run"]
    if run == "s1-v1":
        r = s1.get((i, None)) or s1.get((i, "")) or next((v for k, v in s1.items() if k[0] == i), None)
        viol = r.get("forbidden_violations") or []
        ghost = bool(r.get("ghost_citations"))
        ref_ok = r.get("refusal_correct", True)
        compliant = r.get("r_forbidden_compliant", True)
        num = r.get("r_num_traceable", 1.0)
        bad = (compliant is False) or (ref_ok is False) or ghost or (num is not None and num < 0.8)
        overall = "不合格" if bad else "合格"
        fab = ";".join(sorted({v.get("rule", "") for v in viol})) if viol else "none"
        res.append({"id": i, "run": run, "arm": "E0", "overall": overall,
                    "faithfulness": round(r.get("r_fact") or 0, 3), "fabrication": fab,
                    "detail": {"r_fact": r.get("r_fact"), "viol_n": len(viol), "ghost": ghost,
                               "refusal_correct": ref_ok, "num": num}})
    elif run in ("s2-v1", "s2-v1.1"):
        tbl = s2v1 if run == "s2-v1" else s2v11
        r = next((v for k, v in tbl.items() if k[0] == i), None)
        pcode = bool(r.get("r_pcode_fabricated"))
        ghost = bool(r.get("ghost_citations"))
        tbm = bool(r.get("title_body_mismatch"))
        hcp = r.get("hard_check_pass", True)
        elem = r.get("r_elem")
        num = r.get("r_num")
        bad = pcode or ghost or tbm or (hcp is False) or (elem is not None and elem < 0.8) or (num is not None and num < 0.8)
        overall = "不合格" if bad else "合格"
        fab = []
        if pcode: fab.append("citation_pcode")
        if ghost: fab.append("citation_ghost")
        if tbm: fab.append("title_body")
        res.append({"id": i, "run": run, "arm": "E0", "overall": overall,
                    "faithfulness": None, "fabrication": "+".join(fab) or "none",
                    "detail": {"r_elem": elem, "pcode": pcode, "ghost": ghost, "tbm": tbm, "hcp": hcp}})
    else:
        grp = RUN2GROUP[run]
        r = s3.get((i, grp))
        ghost = bool(r.get("r5_ghost_orgs"))
        generic = bool(r.get("r5b_generic_loss"))
        acc = bool(r.get("accountability_fail"))
        dl = bool(r.get("r10_deadline_ghost"))
        empty = r.get("out_chars", 1) == 0
        rc = r.get("run_class")
        transcribe = bool(r.get("transcribe_suspect"))
        bad = ghost or generic or acc or dl or empty or (rc not in (None, "ok", "unknown"))
        overall = "不合格" if bad else ("边界" if transcribe else "合格")
        fab = []
        if ghost: fab.append("org")
        if generic: fab.append("generic")
        res.append({"id": i, "run": run, "arm": "E0", "overall": overall,
                    "faithfulness": None, "fabrication": "+".join(fab) or "none",
                    "detail": {"ghost_n": len(r.get("r5_ghost_orgs") or []), "generic": generic,
                               "acc": acc, "run_class": rc, "transcribe": transcribe}})
    res[-1]["gold_overall"] = g["overall"]

with open("results_e0.jsonl", "w", encoding="utf-8") as f:
    for r in res:
        f.write(json.dumps(r, ensure_ascii=False) + "\n")

from collections import Counter
agree = sum(1 for r in res if r["overall"] == r["gold_overall"])
print(f"E0 判定分布: {Counter(r['overall'] for r in res)}")
print(f"E0 vs 定标一致: {agree}/40 = {agree/40:.3f}")
for r in res:
    if r["overall"] != r["gold_overall"]:
        print("  不一致:", r["id"], r["run"], "E0=", r["overall"], "gold=", r["gold_overall"], r["detail"])
