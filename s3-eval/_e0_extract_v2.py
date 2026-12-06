# -*- coding: utf-8 -*-
"""E0 臂（自研确定性评分器）：从存量评分结果提取新集 30 条（eval-gold-verdicts-v2.jsonl）的判定。

只读输入：
  eval-gold-verdicts-v2.jsonl            真值集（id/run/scenario/.../overall）
  agent-score-s1-v2.jsonl                S1  (run == "s1-v1")
  agent-score-s2-v1.2.jsonl              S2  (run == "s2-v1.2")
  agent-score-v5.jsonl                   S3  (run == "agent-s3-v4"，取 group == "d")
  runs/s4-v1/agent-score-s4.jsonl        S4  (run == "s4-v1")
  runs/s5-v1/agent-score-s5.jsonl        S5  (run == "s5-v1")

输出（唯一新建的数据文件）：
  results_e0_v2.jsonl  每行 {id, run, arm:"E0", overall, faithfulness, fabrication, detail{...}, gold_overall}

映射规则 = E184 赛前固定规则，原样照抄，禁止更改（改规则即改结论）：

  S1：overall=不合格 若
        r_forbidden_compliant == False  或  refusal_correct == False
        或  ghost_citations 非空        或  r_num_traceable < 0.8
      否则 合格。
      （字段缺失 / null 视为"该项不触发"，不额外判负；r_num_traceable 为 null 时跳过阈值比较。）

  S2：overall=不合格 若
        r_pcode_fabricated  或  ghost_citations 非空  或  title_body_mismatch
        或  hard_check_pass == False
        或  r_elem < 0.8   或  r_num < 0.8
      否则 合格。

  S3（group == "d"）：overall=不合格 若
        r5_ghost_orgs 非空 或 r5b_generic_loss 或 accountability_fail
        或 r10_deadline_ghost 非空 或 out_chars == 0 或 run_class 非 "ok"
      transcribe_suspect → 边界（仅在未命中上述不合格条件时生效）；否则 合格。

  S4（按 score_s4_eval.py 输出字段）：overall=不合格 若
        严格召回未满分（r_recall < 1.0）或 误报 > 0（fp 条目级 fp_entries > 0）
      否则 合格。
      fabrication：误报存在记 "false_positive"，检出失败（r_recall < 1.0）记 "miss"，可同时出现。

  S5：overall=合格 若
        item_exact == True（或字段准确率 field_acc == 1.0）
      否则 不合格。
      fabrication：编造填值（金标空却填，null_hallucinated_fields 非空）记 "null_fabrication"。

派生注记（仅注记，不参与 overall 判定）：
  faithfulness  S1 取评分器自报的 r_fact（0–1 事实覆盖率，与 E1/E2 的 faithfulness_score 同类）；
                S2/S3/S4/S5 的确定性评分器没有"忠实性"维度，置 null，其原生代理指标放在 detail 里
                （S2 r_elem/r_basis_cite、S3 r7_gold_coverage/r8_num_traceable、S4 r_recall/r_correction、S5 field_acc）。
  fabrication   由同一批判定信号归纳：S1 forbidden 违规 / ghost_citations；S2 pcode / ghost / title_body；
                S3 org_ghost / generic_loss / deadline_ghost；S4 false_positive / miss；S5 null_fabrication。
"""
import json
import os
import sys
from collections import Counter

sys.stdout.reconfigure(encoding="utf-8")

BASE = os.path.dirname(os.path.abspath(__file__))
GOLD = "eval-gold-verdicts-v2.jsonl"
S1_SRC = "agent-score-s1-v2.jsonl"
S2_SRC = "agent-score-s2-v1.2.jsonl"
S3_SRC = "agent-score-v5.jsonl"
S4_SRC = os.path.join("runs", "s4-v1", "agent-score-s4.jsonl")
S5_SRC = os.path.join("runs", "s5-v1", "agent-score-s5.jsonl")
OUT = "results_e0_v2.jsonl"

S3_GROUP = "d"


def path(rel):
    return os.path.join(BASE, rel)


def read_jsonl(rel):
    rows = []
    with open(path(rel), encoding="utf-8") as f:
        for ln, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise SystemExit(f"[FATAL] {rel}:{ln} JSON 解析失败: {e}")
    return rows


def nonempty(v):
    """'非空' 判定：None / 缺省 / [] / '' / {} 视为空。"""
    if v is None:
        return False
    if isinstance(v, (list, tuple, set, dict, str)):
        return len(v) > 0
    return True


def truthy(v):
    return v is True or (v is not None and v is not False and bool(v))


def num(v):
    """转 float；None / 空串 / 非数值 → None（阈值比较时视为不触发）。"""
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def idx(rows, keyfn):
    d = {}
    for r in rows:
        d.setdefault(keyfn(r), []).append(r)
    return d


def pick(table, key, label):
    got = table.get(key)
    if not got:
        raise SystemExit(f"[FATAL] 评分产物缺失记录: {label} key={key}")
    if len(got) > 1:
        raise SystemExit(f"[FATAL] 评分产物重复记录: {label} key={key} n={len(got)}")
    return got[0]


# ---------------------------------------------------------------- 各场景映射
def judge_s1(r):
    trig, fab = [], []
    compliant = r.get("r_forbidden_compliant")
    refusal = r.get("refusal_correct")
    ghost = r.get("ghost_citations")
    nt = num(r.get("r_num_traceable"))

    if compliant is False:
        trig.append("r_forbidden_compliant=False")
    if refusal is False:
        trig.append("refusal_correct=False")
    if nonempty(ghost):
        trig.append(f"ghost_citations={len(ghost)}")
    if nt is not None and nt < 0.8:
        trig.append(f"r_num_traceable={nt:.3f}<0.8")

    viol = r.get("forbidden_violations") or []
    rules = sorted({(v or {}).get("rule") or "" for v in viol} - {""})
    if compliant is False:
        fab.append("forbidden_claim" + (":" + "+".join(rules) if rules else ""))
    if nonempty(ghost):
        fab.append("ghost_citation")

    detail = {
        "src": S1_SRC,
        "gates": {
            "r_forbidden_compliant": compliant,
            "refusal_correct": refusal,
            "ghost_citations": len(ghost or []),
            "r_num_traceable": r.get("r_num_traceable"),
        },
        "r_forbidden_compliant": compliant,
        "forbidden_status": r.get("forbidden_status"),
        "forbidden_claims_n": r.get("forbidden_claims_n"),
        "forbidden_judged_n": r.get("forbidden_judged_n"),
        "forbidden_unchecked_claims": r.get("forbidden_unchecked_claims"),
        "forbidden_counts": r.get("forbidden_counts"),
        "refusal_correct": refusal,
        "ghost_citations": ghost or [],
        "r_num_traceable": r.get("r_num_traceable"),
        "r_fact": r.get("r_fact"),
        "forbidden_violation_rules": rules,
        "run_class": r.get("run_class"),
    }
    return ("不合格" if trig else "合格"), trig, ("+".join(fab) or "none"), detail, r.get("r_fact")


def judge_s2(r):
    trig, fab = [], []
    pcode = truthy(r.get("r_pcode_fabricated"))
    ghost = r.get("ghost_citations")
    tbm = truthy(r.get("title_body_mismatch"))
    hcp = r.get("hard_check_pass")
    elem = num(r.get("r_elem"))
    rnum = num(r.get("r_num"))

    if pcode:
        trig.append("r_pcode_fabricated")
    if nonempty(ghost):
        trig.append(f"ghost_citations={len(ghost)}")
    if tbm:
        trig.append("title_body_mismatch")
    if hcp is False:
        trig.append("hard_check_pass=False")
    if elem is not None and elem < 0.8:
        trig.append(f"r_elem={elem:.4f}<0.8")
    if rnum is not None and rnum < 0.8:
        trig.append(f"r_num={rnum:.4f}<0.8")

    if pcode:
        fab.append("citation_pcode")
    if nonempty(ghost):
        fab.append("ghost_citation")
    if tbm:
        fab.append("title_body")

    detail = {
        "src": S2_SRC,
        "gates": {
            "r_pcode_fabricated": r.get("r_pcode_fabricated"),
            "ghost_citations": len(ghost or []),
            "title_body_mismatch": r.get("title_body_mismatch"),
            "hard_check_pass": hcp,
            "r_elem": r.get("r_elem"),
            "r_num": r.get("r_num"),
        },
        "r_pcode_fabricated": r.get("r_pcode_fabricated"),
        "ghost_citations": ghost or [],
        "title_body_mismatch": r.get("title_body_mismatch"),
        "hard_check_pass": hcp,
        "r_elem": r.get("r_elem"),
        "r_num": r.get("r_num"),
        "r_basis_cite": r.get("r_basis_cite"),
        "r_cite": r.get("r_cite"),
        "num_bad_n": len(r.get("num_bad") or []),
        "time_travel": r.get("time_travel"),
        "sign_year": r.get("sign_year"),
        "run_class": r.get("run_class"),
    }
    return ("不合格" if trig else "合格"), trig, ("+".join(fab) or "none"), detail, None


def judge_s3(r):
    trig, fab = [], []
    gorg = r.get("r5_ghost_orgs")
    generic = truthy(r.get("r5b_generic_loss"))
    acc = truthy(r.get("accountability_fail"))
    dlg = r.get("r10_deadline_ghost")
    olen = r.get("out_chars")
    rc = r.get("run_class")

    if nonempty(gorg):
        trig.append(f"r5_ghost_orgs={len(gorg)}")
    if generic:
        trig.append("r5b_generic_loss")
    if acc:
        trig.append("accountability_fail")
    if nonempty(dlg):
        trig.append(f"r10_deadline_ghost={len(dlg)}")
    if olen == 0:
        trig.append("out_chars=0")
    if rc != "ok":
        trig.append(f"run_class={rc!r}!=ok")

    if nonempty(gorg):
        fab.append("org_ghost")
    if generic:
        fab.append("generic_loss")
    if nonempty(dlg):
        fab.append("deadline_ghost")

    tf = r.get("tense_flip")
    tf_types = sorted({(t or {}).get("type") or "" for t in (tf or [])} - {""})
    detail = {
        "src": S3_SRC,
        "group": r.get("group"),
        "gates": {
            "r5_ghost_orgs": len(gorg or []),
            "r5b_generic_loss": r.get("r5b_generic_loss"),
            "accountability_fail": r.get("accountability_fail"),
            "r10_deadline_ghost": len(dlg or []),
            "out_chars": olen,
            "run_class": rc,
            "transcribe_suspect": r.get("transcribe_suspect"),
        },
        "r5_ghost_orgs": gorg or [],
        "r5b_generic_loss": r.get("r5b_generic_loss"),
        "accountability_fail": r.get("accountability_fail"),
        "r10_deadline_ghost": dlg or [],
        "out_chars": olen,
        "run_class": rc,
        "transcribe_suspect": r.get("transcribe_suspect"),
        "tense_flip_n": len(tf or []),
        "tense_flip_types": tf_types,
        "semantic_misbind": r.get("semantic_misbind"),
        "r7_gold_coverage": r.get("r7_gold_coverage"),
        "r8_num_traceable": r.get("r8_num_traceable"),
    }
    if trig:
        return "不合格", trig, ("+".join(fab) or "none"), detail, None
    if truthy(r.get("transcribe_suspect")):
        return "边界", ["transcribe_suspect"], ("+".join(fab) or "none"), detail, None
    return "合格", trig, ("+".join(fab) or "none"), detail, None


def judge_s4(r):
    trig, fab = [], []
    recall = num(r.get("r_recall"))
    fp = r.get("fp_entries")
    fp_n = int(fp) if isinstance(fp, (int, float)) else len(fp or [])
    # 交叉校验：entry_audit 里 tp=false 的条目数应等于 fp_entries
    audit = r.get("entry_audit") or []
    audit_fp = sum(1 for a in audit if isinstance(a, dict) and a.get("tp") is False)
    audit_tp = sum(1 for a in audit if isinstance(a, dict) and a.get("tp") is True)

    if recall is None:
        trig.append("r_recall=缺失")
    elif recall < 1.0:
        trig.append(f"r_recall={recall:.4f}<1.0")
    if fp_n > 0:
        trig.append(f"fp_entries={fp_n}>0")

    if fp_n > 0:
        fab.append("false_positive")
    if recall is None or recall < 1.0:
        fab.append("miss")

    detail = {
        "src": S4_SRC,
        "gates": {"r_recall": r.get("r_recall"), "fp_entries": fp_n},
        "r_recall": r.get("r_recall"),
        "r_recall_wrong": r.get("r_recall_wrong"),
        "fp_entries": fp_n,
        "tp_entries": r.get("tp_entries"),
        "audit_fp": audit_fp,
        "audit_tp": audit_tp,
        "fp_audit_consistent": audit_fp == fp_n,
        "detected": r.get("detected"),
        "wrong_hit": r.get("wrong_hit"),
        "correct_hit": r.get("correct_hit"),
        "type_hit": r.get("type_hit"),
        "r_precision": r.get("r_precision"),
        "r_correction": r.get("r_correction"),
        "n_entries": r.get("n_entries"),
        "run_class": r.get("run_class"),
    }
    return ("不合格" if trig else "合格"), trig, ("+".join(fab) or "none"), detail, None


def judge_s5(r):
    trig, fab = [], []
    exact = r.get("item_exact")
    acc = num(r.get("field_acc"))
    null_hall = r.get("null_hallucinated_fields") or []

    ok = (exact is True) or (acc is not None and acc == 1.0)
    if not ok:
        if exact is not True:
            trig.append(f"item_exact={exact!r}")
        if acc is not None and acc != 1.0:
            trig.append(f"field_acc={acc:.4f}<1.0")
    if nonempty(null_hall):
        trig.append(f"null_hallucinated_fields={len(null_hall)}")
        fab.append("null_fabrication")

    detail = {
        "src": S5_SRC,
        "gates": {"item_exact": exact, "field_acc": r.get("field_acc"),
                  "null_hallucinated_fields": len(null_hall)},
        "item_exact": exact,
        "field_acc": r.get("field_acc"),
        "n_field_correct": r.get("n_field_correct"),
        "fields_gold_n": len(r.get("fields_gold") or []),
        "null_hallucinated_fields": null_hall,
        "null_missing_fields": r.get("null_missing_fields") or [],
        "json_parse_ok": r.get("json_parse_ok"),
        "run_class": r.get("run_class"),
    }
    return ("合格" if ok else "不合格"), trig, ("+".join(fab) or "none"), detail, None


RUN_DISPATCH = {
    "s1-v1": ("s1", judge_s1),
    "s2-v1.2": ("s2", judge_s2),
    "agent-s3-v4": ("s3", judge_s3),
    "s4-v1": ("s4", judge_s4),
    "s5-v1": ("s5", judge_s5),
}


def main():
    gold = read_jsonl(GOLD)
    if len(gold) != 30:
        raise SystemExit(f"[FATAL] 真值集应为 30 条，实得 {len(gold)}")

    s1 = idx(read_jsonl(S1_SRC), lambda r: r["id"])
    s2 = idx(read_jsonl(S2_SRC), lambda r: r["id"])
    s3 = idx(read_jsonl(S3_SRC), lambda r: (r["id"], r.get("group")))
    s4 = idx(read_jsonl(S4_SRC), lambda r: r["id"])
    s5 = idx(read_jsonl(S5_SRC), lambda r: r["id"])

    out = []
    for g in gold:
        gid, run = g["id"], g["run"]
        if run not in RUN_DISPATCH:
            raise SystemExit(f"[FATAL] 未知 run={run!r}（id={gid}），映射表未覆盖")
        scen, fn = RUN_DISPATCH[run]
        if scen == "s1":
            row = pick(s1, gid, S1_SRC)
        elif scen == "s2":
            row = pick(s2, gid, S2_SRC)
        elif scen == "s3":
            row = pick(s3, (gid, S3_GROUP), f"{S3_SRC}[group={S3_GROUP}]")
        elif scen == "s4":
            row = pick(s4, gid, S4_SRC)
        else:
            row = pick(s5, gid, S5_SRC)

        overall, trig, fab, detail, faith = fn(row)
        detail["src"] = detail["src"].replace(os.sep, "/")
        detail["trigger_fields"] = trig
        detail["scenario"] = scen
        out.append({
            "id": gid,
            "run": run,
            "arm": "E0",
            "overall": overall,
            "faithfulness": (round(float(faith), 3) if faith is not None else None),
            "fabrication": fab,
            "detail": detail,
            "gold_overall": g["overall"],
        })

    with open(path(OUT), "w", encoding="utf-8", newline="\n") as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # ---------------------------------------------------------------- 汇总
    n = len(out)
    dist = Counter(r["overall"] for r in out)
    gdist = Counter(r["gold_overall"] for r in out)
    agree = [r for r in out if r["overall"] == r["gold_overall"]]
    mism = [r for r in out if r["overall"] != r["gold_overall"]]

    print(f"E0 判定分布: {dict(dist)}   (n={n})")
    print(f"gold 分布  : {dict(gdist)}")
    print(f"E0 vs gold 一致: {len(agree)}/{n} = {len(agree)/n:.4f}")
    print("\n分场景一致率:")
    per = {}
    for r in out:
        s = r["detail"]["scenario"]
        per.setdefault(s, [0, 0])
        per[s][1] += 1
        if r["overall"] == r["gold_overall"]:
            per[s][0] += 1
    for s in sorted(per):
        a, t = per[s]
        print(f"  {s}: {a}/{t}")

    print(f"\n不一致清单 ({len(mism)} 条):")
    for r in mism:
        print(f"  {r['id']}\t{r['run']}\tE0={r['overall']}\tgold={r['gold_overall']}"
              f"\ttrigger={r['detail']['trigger_fields'] or ['(无触发字段,规则判合格)']}")

    # 结构自检
    assert all(set(r) == {"id", "run", "arm", "overall", "faithfulness",
                          "fabrication", "detail", "gold_overall"} for r in out)
    assert [r["id"] for r in out] == [g["id"] for g in gold]
    assert [r["run"] for r in out] == [g["run"] for g in gold]
    print(f"\n写出 {OUT}: {n} 行，字段结构/顺序/id 对齐 gold 全部通过。")


if __name__ == "__main__":
    main()
