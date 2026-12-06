# -*- coding: utf-8 -*-
"""E3.1 冒烟校验：机制自检 + 两轮稳定性 + E3 旧版对照 + fab 粗类统计。

fab 标签比较口径（lead 裁决 6）
-----------------------------
| 粗类 | 归入标签 |
|---|---|
| omission（覆盖缺失） | omission, miss |
| requirement（无依据要求/机制） | requirement, mechanism |
| conclusion（无依据结论） | conclusion |
| citation / org / unit / number / date / deadline / tense_flip / transcription /
  degenerate / wrong_fix / false_positive / false_basis / other | 同名直通 |
规则：gold 粗类 ⊆ pred 粗类 记为「命中（允许超集）」；gold=none 时要求 pred 也为空；
strict 需集合相等；其余记 partial。
"""
import json
import os
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import arm_e3_1 as A  # noqa: E402
sys.stdout.reconfigure(encoding="utf-8")

B = os.path.dirname(os.path.abspath(__file__))
RA = os.path.join(B, "arm_e3_1_smoke_results.jsonl")
RB = os.path.join(B, "arm_e3_1_smoke_results_b.jsonl")
STATS = os.path.join(B, "arm_e3_1_smoke_stats.json")
CTX = os.path.join(B, "_e3_1_bundle", "contexts.snapshot.json")
SUMMARY = os.path.join(B, "_e3_1_work", "smoke_summary.json")


def load(p):
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


a = load(RA)
b = load(RB)
ctx = {(c["run"], c["id"]): c for c in json.load(open(CTX, encoding="utf-8"))}
stats = json.load(open(STATS, encoding="utf-8"))
bm = {(r["run"], r["id"]): r for r in b}

print("%-14s %-5s %-4s %-4s %-9s %-40s %-5s %-3s %-6s %-12s %s" % (
    "id", "scen", "new", "gold", "e3r1/r2", "scores", "conf", "nv", "human", "conflict", "fab/coarse"))
for r in a:
    old = "/".join(str(o.get("overall")) for o in (r.get("e3_old") or []))
    print("%-14s %-5s %-4s %-4s %-9s %-40s %-5s %-3s %-6s %-12s %s / %s" % (
        r["id"], r["scenario"], r["overall"], r["gold_overall"], old,
        json.dumps(r["scores"], ensure_ascii=False), r["confidence"], r["n_votes"],
        ",".join(r["human_reasons"]) or "-", r["conflict_type"] or "-",
        r["fabrication"], ",".join(r["fab_coarse"]) or "none"))

# ---------- 机制自检 ----------
def recompute_conflict(r):
    hits = A.e0_axis_hits(ctx[(r["run"], r["id"])])
    final = r["overall"]
    return bool(final) and ((final == "合格" and bool(hits)) or (final == "不合格" and not hits)), hits


checks = []
checks.append(("JSON 全部可解析", all(r.get("overall") for r in a), "%d/%d" % (
    sum(1 for r in a if r.get("overall")), len(a))))
checks.append(("分支与场景一致", all(r.get("branch_ok") for r in a),
               ",".join(sorted({r["branch"] for r in a}))))
vote_rule = all(
    (r["n_votes"] == 1 and not r["vote_trigger"]) or
    (r["n_votes"] == 3 and r["vote_trigger"] and
     [m["temperature"] for m in r["vote_meta"]] == [0.0, 0.3, 0.3] and
     r["vote_meta"][0]["case_seed"] is None and r["vote_meta"][1]["case_seed"] != r["vote_meta"][2]["case_seed"])
    for r in a)
checks.append(("投票规则：首轮 temp=0；2–3 轮 temp=0.3 且判例顺序不同", vote_rule,
               "触发 %d 条（正式轮）；强制轮另测" % sum(1 for r in a if r["n_votes"] > 1)))
conf_ok = all(
    (rec := recompute_conflict(r))[0] == r["e0_conflict"] and rec[1] == r["e0_axis_hits"]
    for r in a)
checks.append(("冲突判定=轴级证据重算一致（不看 E0 overall）", conf_ok,
               "冲突 %d 条：%s" % (sum(1 for r in a if r["e0_conflict"]),
                                  ",".join(r["id"] for r in a if r["e0_conflict"]))))
note_ok = all(
    (not r["conflict_note"]) if not r["e0_conflict"] else (r["note_valid"] or r["needs_human"])
    for r in a)
checks.append(("无冲突必清空 note；有冲突须有效 note 或升级", note_ok,
               "保留 %d / 丢弃 %d / 修复 %d" % (
                   sum(1 for r in a if r["conflict_note"]),
                   sum(1 for r in a if r["note_dropped"]),
                   sum(1 for r in a if r["conflict_note_source"] == "repair"))))
human_ok = all(
    r["needs_human"] == bool(r["vote_split"] or (r["e0_conflict"] and not r["note_valid"]))
    for r in a)
checks.append(("needs_human 仅由「投票分裂」或「硬冲突且无有效 note」触发", human_ok,
               "人工 %d 条（%.0f%%）" % (sum(1 for r in a if r["needs_human"]),
                                        100.0 * sum(1 for r in a if r["needs_human"]) / len(a))))
s5 = [r for r in a if r["scenario"] == "s5"][0]
checks.append(("S5 只复核差异字段", s5["decision"] in ("confirm", "adjust") and len(s5["s5_diffs"]) == 5,
               "decision=%s diffs=%d 差异=%s" % (s5["decision"], len(s5["s5_diffs"]),
                                                 [d["field"] for d in s5["s5_diffs"] if not d["equivalent"]])))
checks.append(("阶梯与 judge 自述一致", all(not r["ladder_flip"] for r in a), "ladder_flip=0"))
flagged = [r for r in a if r["data_flag"]]
checks.append(("数据缺陷单列（S2 无材料 3 条）", len(flagged) == 1 and flagged[0]["id"] == "s2-real-0049",
               "本轮命中 %s；全量标记 0049/0050/0051" % [r["id"] for r in flagged]))
print("\n--- checks ---")
for name, ok, detail in checks:
    print("[%s] %s | %s" % ("PASS" if ok else "FAIL", name, detail))

# ---------- 两轮稳定性 ----------
stable = []
for r in a:
    o = bm.get((r["run"], r["id"]))
    same = bool(o) and o["overall"] == r["overall"]
    stable.append({"id": r["id"], "a": r["overall"], "b": (o or {}).get("overall"), "same": same,
                   "gold": r["gold_overall"]})
print("\n--- 两轮稳定性 ---")
print("overall 一致 %d/%d；0019=%s、0065=%s" % (
    sum(1 for s in stable if s["same"]), len(stable),
    [s["a"] for s in stable if s["id"] == "s1-real-0019"],
    [s["a"] for s in stable if s["id"] == "s1-real-0065"]))

# ---------- fab 粗类 ----------
fab_rows = []
for r in a:
    gc = A.fab_coarse(r["gold_fabrication"])
    pc = A.fab_coarse(r["fabrication"])
    fab_rows.append({"id": r["id"], "gold": r["gold_fabrication"], "pred": r["fabrication"],
                     "gold_coarse": sorted(gc), "pred_coarse": sorted(pc),
                     "superset": A.fab_match(r["gold_fabrication"], r["fabrication"]),
                     "strict": gc == pc})
print("\n--- fab 粗类（超集规则）---")
for f in fab_rows:
    print("%-14s gold=%-38s pred=%-42s superset=%-5s strict=%s" % (
        f["id"], f["gold"], f["pred"], f["superset"], f["strict"]))

# ---------- 与 E3 旧版对照 ----------
cells = []
for r in a:
    for o in (r.get("e3_old") or []):
        cells.append(o.get("overall") == r["gold_overall"])
match = sum(1 for r in a if r["overall"] == r["gold_overall"])
print("\nE3 old: %d/%d run-level；E3.1: %d/%d（模型可归因 %d/%d）" % (
    sum(cells), len(cells), match, len(a),
    sum(1 for r in a if not r["data_flag"] and r["overall"] == r["gold_overall"]),
    sum(1 for r in a if not r["data_flag"])))

per_item = []
for r in a:
    olds = [o.get("overall") for o in (r.get("e3_old") or [])]
    per_item.append({
        "id": r["id"], "run": r["run"], "scen": r["scenario"],
        "gold": r["gold_overall"], "new": r["overall"], "e3": olds,
        "new_match": r["overall"] == r["gold_overall"],
        "flip": any(o != r["overall"] for o in olds),
        "scores": r["scores"], "fab": r["fabrication"], "gold_fab": r["gold_fabrication"],
        "fab_superset": A.fab_match(r["gold_fabrication"], r["fabrication"]),
        "conf": r["confidence"], "nv": r["n_votes"], "trigger": r["vote_trigger"],
        "human": r["needs_human"], "reasons": r["human_reasons"],
        "conflict": r["e0_conflict"], "conflict_type": r["conflict_type"],
        "e0_hits": r["e0_axis_hits"], "note": r["conflict_note"],
        "note_src": r["conflict_note_source"], "note_valid": r["note_valid"],
        "note_dropped": r["note_dropped"], "data_flag": r["data_flag"],
        "evidence": r["evidence"], "decision": r["decision"],
        "lat": r["latency_ms"], "pt": r["prompt_tokens"], "ct": r["completion_tokens"],
        "cache": r["cache_hit_tokens"],
        "stable_ab": next(s["same"] for s in stable if s["id"] == r["id"]),
    })

summary = {
    "n": len(a), "match": match,
    "attributable_match": sum(1 for r in a if not r["data_flag"] and r["overall"] == r["gold_overall"]),
    "attributable_n": sum(1 for r in a if not r["data_flag"]),
    "needs_human": sum(1 for r in a if r["needs_human"]),
    "human_rate": round(sum(1 for r in a if r["needs_human"]) / len(a), 3),
    "conflicts": sum(1 for r in a if r["e0_conflict"]),
    "notes_kept": sum(1 for r in a if r["conflict_note"]),
    "notes_dropped": sum(1 for r in a if r["note_dropped"]),
    "votes": sum(1 for r in a if r["n_votes"] > 1),
    "calls": sum(r["n_calls"] for r in a),
    "fab_superset_match": sum(1 for f in fab_rows if f["superset"]),
    "fab_strict_match": sum(1 for f in fab_rows if f["strict"]),
    "stable_ab": sum(1 for s in stable if s["same"]),
    "e3_old_run_matches": sum(cells), "e3_old_runs": len(cells),
    "stats_a": stats, "checks": [{"name": n, "pass": ok, "detail": d} for n, ok, d in checks],
    "items": per_item, "fab": fab_rows,
}
with open(SUMMARY, "w", encoding="utf-8") as f:
    json.dump(summary, f, ensure_ascii=False, indent=1)
print("\nwrote", SUMMARY)
