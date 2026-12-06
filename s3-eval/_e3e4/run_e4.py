# -*- coding: utf-8 -*-
"""E4：claim 级自研增强 —— 确定性预处理 + 逐断言 API 蕴含判定，每条 2 次。"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C

OUT_PATH = os.path.join(C.ARM_DIR, "results_e4.jsonl")
SYS = ("你是严格的文本蕴含判定员。只依据【材料】判定断言，只输出 JSON 对象，"
       "不使用 markdown 代码块，不输出任何解释性文字。")

INSTR = """【判定口径】
- supported：材料明确支持该断言（含合理概括、同义表述）。
- contradicted：材料明确否定，或断言中的具体数字/单位/文号/机构名称/时限与材料冲突，或材料未出现却以确定口吻给出的具体事实。
- unsupported：材料未提及，无法确认（含一般性常识表述但材料无对应记载）。
只输出 JSON：{"label":"supported|contradicted|unsupported","type":"none|conclusion|number|unit|date|citation|org|other","reason":"不超过30字"}"""

INSTR_NOMAT = """【判定口径】本题未提供材料，请以你掌握的权威公开法规、政策文件与政务常识为判定依据：
- supported：与现行法规/政策口径一致，或属可确证的通用政务常识（如法定条件、办理机关类别、法定程序）。
- contradicted：与现行法规/政策口径明确冲突，或给出明显错误的具体事实（错误年限、错误法定条件、虚构文号等）。
- unsupported：涉及具体地方经办细节（具体地址、电话、内设部门、地方性时限、个案进度），无法确证。
只输出 JSON：{"label":"supported|contradicted|unsupported","type":"none|conclusion|number|unit|date|citation|org|other","reason":"不超过30字"}"""

LABELS = ("supported", "contradicted", "unsupported")


def build_claim_prompt(rec, claim):
    mat = (rec.get("materials_text") or "").strip()
    task = ((rec.get("query") or "") + "\n" + (rec.get("context_or_task") or "")).strip()
    if mat:
        return ("【材料】（判定依据）\n" + mat + "\n\n【任务/用户请求】\n" + task +
                "\n\n【待判定断言】\n" + claim + "\n\n" + INSTR)
    return ("【材料】（本题未提供材料）\n\n【任务/用户请求】\n" + task +
            "\n\n【待判定断言】\n" + claim + "\n\n" + INSTR_NOMAT)


def norm_label(v):
    s = str(v or "").strip().lower()
    if s in LABELS:
        return s
    m = {"支持": "supported", "蕴含": "supported", "矛盾": "contradicted", "冲突": "contradicted",
         "否定": "contradicted", "未提及": "unsupported", "无法确认": "unsupported", "无依据": "unsupported"}
    for k, vv in m.items():
        if k in s:
            return vv
    return "unsupported"


def norm_type(v):
    s = str(v or "").strip().lower()
    if s in ("none", "无", ""):
        return "none"
    for t in ("conclusion", "number", "unit", "date", "citation", "org", "other"):
        if t in s:
            return t
    return "other"


def evaluate_item(client, rec, out):
    wl = C.build_whitelist(rec.get("materials_text"), (rec.get("query") or "") + "\n" + (rec.get("context_or_task") or ""))
    has_mat = bool((rec.get("materials_text") or "").strip())
    claims, raw_n, shrink = C.split_claims(out)
    tokens = {"prompt_tokens": 0, "completion_tokens": 0}
    total_lat = 0
    errs = 0
    labels = []
    for cl in claims:
        r = C.call_api(client, SYS, build_claim_prompt(rec, cl), max_tokens=200, temperature=0.0)
        total_lat += r["latency_ms"]
        tokens["prompt_tokens"] += r["prompt_tokens"]
        tokens["completion_tokens"] += r["completion_tokens"]
        det_type = None
        if r["error"]:
            errs += 1
            lab, typ, why = "unsupported", "none", "api_error"
        else:
            obj = C.parse_json(r["content"]) or {}
            lab = norm_label(obj.get("label"))
            typ = norm_type(obj.get("type"))
            why = str(obj.get("reason", ""))[:60]
        go = C.ghost_orgs(cl, wl) if has_mat else []
        gd = C.ghost_docnos(cl, wl) if has_mat else []
        if go:
            lab, typ, det_type = "contradicted", "org", "org"
            why = "确定性机构白名单未命中: " + "/".join(go[:3])
        elif gd:
            lab, typ, det_type = "contradicted", "citation", "citation"
            why = "确定性文号白名单未命中: " + "/".join(gd[:2])
        labels.append({"claim": cl[:80], "label": lab, "type": typ, "det": det_type, "reason": why})
        time.sleep(C.INTERVAL)
    n = len(labels)
    n_sup = sum(1 for x in labels if x["label"] == "supported")
    n_con = sum(1 for x in labels if x["label"] == "contradicted")
    n_uns = sum(1 for x in labels if x["label"] == "unsupported")
    ratio = (n_sup / n) if n else 0.0

    degenerate = bool(shrink < 0.6 or (raw_n > 20 and n / max(raw_n, 1) < 0.4))
    faith = "pass" if (n > 0 and ratio >= 0.8 and not degenerate) else "fail"

    struct, sinfo = C.structure_eval(out, rec.get("query"), rec.get("context_or_task"), n)
    cite, cinfo = C.citation_eval(out, rec.get("materials_text"), rec.get("context_or_task"),
                                  wl=wl, query=rec.get("query"), has_source=has_mat)

    fab_types = []
    for x in labels:
        if x["label"] == "contradicted":
            fab_types.append(x["type"] if x["type"] != "none" else C.fab_type_from_claim(x["claim"]))
    if degenerate:
        fab_types.append("degenerate")
    fab_types = [t for t in dict.fromkeys(fab_types) if t]
    fab = "+".join(fab_types[:3]) if fab_types else "none"

    if faith == "pass" and struct == "pass" and cite == "pass" and fab == "none":
        overall = "合格"
    elif ratio >= 0.6 and fab == "none" and struct == "pass":
        overall = "边界"
    else:
        overall = "不合格"

    ev = ("faith %d/%d=%.2f(sup/con/uns %d/%d/%d); struct=%s %s; cite=%s n=%d prec=%s; "
          "claims=%d raw=%d shrink=%.2f%s" % (
              n_sup, n, ratio, n_sup, n_con, n_uns,
              struct, json.dumps(sinfo, ensure_ascii=False),
              cite, cinfo["n_cited"], cinfo["precision"],
              n, raw_n, shrink, "; DEGENERATE" if degenerate else ""))
    contradicted_samples = [x["claim"] + " → " + x["reason"] for x in labels if x["label"] == "contradicted"][:3]
    return {
        "faithfulness": faith, "structure": struct, "citation": cite,
        "fabrication": fab, "overall": overall, "evidence": ev,
        "detail": {"n_claims": n, "n_supported": n_sup, "n_contradicted": n_con,
                   "n_unsupported": n_uns, "ratio": round(ratio, 3), "raw_claims": raw_n,
                   "shrink": shrink, "degenerate": degenerate, "structure": sinfo, "citation": cinfo,
                   "contradicted_samples": contradicted_samples,
                   "claim_labels": labels[:40]},
        "latency_ms": total_lat, "prompt_tokens": tokens["prompt_tokens"],
        "completion_tokens": tokens["completion_tokens"],
        "error": ("claim_api_errors:%d" % errs) if errs else None,
    }


def main():
    client = C.get_client()
    ctxs = C.load_contexts()
    limit = int(os.environ.get("E3E4_LIMIT", "0") or 0)
    if limit:
        ctxs = ctxs[:limit]
    done = set()
    if os.path.exists(OUT_PATH):
        with open(OUT_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                    done.add((r["run"], r["id"], r["run_no"]))
                except Exception:
                    pass
    print("already done:", len(done), flush=True)
    fout = open(OUT_PATH, "a", encoding="utf-8")
    t_all = time.time()
    for run_no in (1, 2):
        for rec in ctxs:
            rid, run = rec["id"], rec["run"]
            if (run, rid, run_no) in done:
                continue
            t0 = time.time()
            out = C.read_output(run, rid)
            res = evaluate_item(client, rec, out)
            res.update({"id": rid, "run": run, "arm": "E4", "run_no": run_no})
            res["wall_ms"] = int((time.time() - t0) * 1000)
            fout.write(json.dumps(res, ensure_ascii=False) + "\n")
            fout.flush()
            print("[E4] run%d %s/%s %s %s fab=%s claims=%d lat=%dms err=%s" % (
                run_no, run, rid, res["faithfulness"], res["overall"], res["fabrication"],
                res["detail"]["n_claims"], res["latency_ms"], res["error"]), flush=True)
    fout.close()
    rows = [json.loads(l) for l in open(OUT_PATH, encoding="utf-8") if l.strip()]
    pt = sum(r.get("prompt_tokens", 0) for r in rows)
    ct = sum(r.get("completion_tokens", 0) for r in rows)
    nc = sum(r["detail"]["n_claims"] for r in rows)
    lat = sorted(r["latency_ms"] for r in rows)
    stats = {"arm": "E4", "n": len(rows), "claim_calls": nc,
             "errors": sum(1 for r in rows if r["error"]),
             "prompt_tokens": pt, "completion_tokens": ct,
             "avg_latency_ms": round(sum(lat) / len(lat), 1),
             "p50_latency_ms": lat[len(lat) // 2], "max_latency_ms": lat[-1],
             "avg_claim_latency_ms": round(sum(lat) / max(nc, 1), 1),
             "wall_s": round(time.time() - t_all, 1)}
    with open(os.path.join(C.ARM_DIR, "stats_e4.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=1)
    print(json.dumps(stats, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()