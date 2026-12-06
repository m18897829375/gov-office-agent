# -*- coding: utf-8 -*-
"""对 agent 产出做确定性评分（无 LLM judge）。

指标：
  R1 结论句      R2 条目覆盖      R3 责任单位召回   R4 责任人召回
  R5 疑似编造    R6 长度比        R7 字符重合度     R8 数字可溯源
"""
import json
import re
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent
RUNS = DIR / "runs" / "agent-s3-v1"

ORG = re.compile(r"(?:区|市|县|镇)[\u4e00-\u9fa5（）]{1,12}?(?:局|委员会|办公室|中心|大队|分局|院)")
PERSON = re.compile(r"([\u4e00-\u9fa5]{2,3})同志")
NUM = re.compile(r"\d+(?:\.\d+)?")
ITEM = re.compile(r"(?:^|[。；;\s])([一二三四五六]要|[一二三四五六]是|\d[.、])")
DECIDE = re.compile(r"会议(确定|原则同意|同意|要求|指出|议定)|经研究决定")
GENERIC = re.compile(r"(各镇街|各有关部门|有关单位|相关部门|各部门单位|区直各部门)")


def org_hit(g: str, outs: set) -> bool:
    """简称/全称都能算命中：包含关系或高相似。"""
    from difflib import SequenceMatcher
    for o in outs:
        if g in o or o in g:
            return True
        if SequenceMatcher(None, g, o).ratio() >= 0.7:
            return True
    return False


def bigrams(s: str) -> set:
    s = re.sub(r"[\s，。；：、“”\"'（）()《》]", "", s)
    return {s[i:i + 2] for i in range(len(s) - 1)}


def pick_items(text: str) -> list[str]:
    flat = re.sub(r"\s+", "", text)
    return [m.group(1) for m in ITEM.finditer(flat)]


def score_one(out: str, gold: str, material: str) -> dict:
    o_org, g_org = set(ORG.findall(out)), set(ORG.findall(gold))
    m_org = set(ORG.findall(material))
    o_per, g_per = set(PERSON.findall(out)), set(PERSON.findall(gold))

    ghost = sorted(u for u in o_org if u not in material and u not in gold)
    org_recall = (sum(1 for g in g_org if org_hit(g, o_org)) / len(g_org)) if g_org else None
    per_recall = len(o_per & g_per) / len(g_per) if g_per else None
    # 责任主体泛化：金标点了具体单位，输出却用"各镇街/有关部门"泛化掉
    generic_loss = bool(g_org) and not g_org & o_org and bool(GENERIC.search(out))

    o_num = NUM.findall(out)
    src = set(NUM.findall(material)) | set(NUM.findall(gold))
    num_ok = sum(1 for n in o_num if n in src) / len(o_num) if o_num else 1.0

    bg = bigrams(gold)
    bo = bigrams(out)
    sim = len(bg & bo) / len(bg) if bg else 0.0

    return {
        "out_chars": len(out),
        "gold_chars": len(gold),
        "len_ratio": round(len(out) / max(1, len(gold)), 2),
        "r1_decision": bool(DECIDE.search(out)),
        "r2_items_out": len(pick_items(out)),
        "r2_items_gold": len(pick_items(gold)),
        "r3_org_recall": None if org_recall is None else round(org_recall, 3),
        "r4_person_recall": None if per_recall is None else round(per_recall, 3),
        "r5_ghost_orgs": ghost,
        "r5b_generic_loss": generic_loss,
        "r6_len_ratio": round(len(out) / max(1, len(gold)), 2),
        "r7_gold_coverage": round(sim, 3),
        "r8_num_traceable": round(num_ok, 3),
    }


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--items-file", default="s3-eval-set-v1.jsonl")
    ap.add_argument("--out-prefix", default="agent-score-v1")
    a = ap.parse_args()
    src = DIR / a.items_file
    items = {i["id"]: i for i in
             (json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip())}
    rows = []
    for pid, it in sorted(items.items()):
        d = RUNS / pid
        if not (d / "output.md").exists():
            print(f"[skip] {pid} 无产物")
            continue
        out = (d / "output.md").read_text("utf-8").strip()
        gold = it["expected"]["gold_answer"]
        material = it["input"]["documents"][0]["text"]
        meta = json.loads((d / "meta.json").read_text("utf-8")) if (d / "meta.json").exists() else {}
        s = score_one(out, gold, material)
        s.update(id=pid, steps=meta.get("steps"), checks=meta.get("checks"),
                 elapsed_s=meta.get("elapsed_s"), difficulty=it["difficulty"],
                 origin=it.get("origin", "daiyue"))
        rows.append(s)

    (DIR / f"{a.out_prefix}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    def agg(key):
        vals = [r[key] for r in rows if r[key] is not None]
        return round(statistics.mean(vals), 3) if vals else None

    print(f"{'id':<14}{'步':>3}{'检':>3}{'字':>6}{'比':>6}{'R1':>4}{'条':>4}{'单位':>7}{'人':>6}{'重合':>7}{'数字':>6}{'编造':>5}{'泛化':>5}")
    for r in rows:
        print(f"{r['id']:<14}{r['steps'] or 0:>3}{r['checks'] or 0:>3}{r['out_chars']:>6}{r['len_ratio']:>6.2f}"
              f"{'Y' if r['r1_decision'] else 'N':>4}{r['r2_items_out']:>4}"
              f"{(r['r3_org_recall'] if r['r3_org_recall'] is not None else -1):>7.2f}"
              f"{(r['r4_person_recall'] if r['r4_person_recall'] is not None else -1):>6.2f}"
              f"{r['r7_gold_coverage']:>7.3f}{r['r8_num_traceable']:>6.2f}"
              f"{len(r['r5_ghost_orgs']):>5}{'G' if r['r5b_generic_loss'] else '-':>5}")

    summary = {
        "n": len(rows),
        "r1_decision_rate": round(sum(1 for r in rows if r["r1_decision"]) / len(rows), 3),
        "r3_org_recall_mean": agg("r3_org_recall"),
        "r4_person_recall_mean": agg("r4_person_recall"),
        "r7_gold_coverage_mean": agg("r7_gold_coverage"),
        "r8_num_traceable_mean": agg("r8_num_traceable"),
        "len_ratio_median": round(statistics.median(r["len_ratio"] for r in rows), 2),
        "items_out_mean": round(statistics.mean(r["r2_items_out"] for r in rows), 1),
        "items_gold_mean": round(statistics.mean(r["r2_items_gold"] for r in rows), 1),
        "items_cover_rate": round(sum(min(1.0, r["r2_items_out"] / max(1, r["r2_items_gold"])) for r in rows) / len(rows), 3),
        "ghost_items": sum(1 for r in rows if r["r5_ghost_orgs"]),
        "ghost_total": sum(len(r["r5_ghost_orgs"]) for r in rows),
        "generic_loss_items": sum(1 for r in rows if r["r5b_generic_loss"]),
        "empty_outputs": sum(1 for r in rows if r["out_chars"] == 0),
        "avg_steps": round(statistics.mean(r["steps"] or 0 for r in rows), 2),
        "avg_elapsed_s": round(statistics.mean(r["elapsed_s"] or 0 for r in rows), 1),
    }
    (DIR / f"{a.out_prefix}-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n===== 汇总 =====")
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    # 按来源分组
    by_origin = {}
    for r in rows:
        by_origin.setdefault(r["origin"], []).append(r)
    print("\n===== 按来源 =====")
    for o, rs in by_origin.items():
        org = [x["r3_org_recall"] for x in rs if x["r3_org_recall"] is not None]
        print(f"{o:<10} n={len(rs):<3} 结论句={sum(1 for x in rs if x['r1_decision'])}/{len(rs)}  "
              f"单位召回={round(statistics.mean(org),3) if org else '-'}  "
              f"重合={round(statistics.mean(x['r7_gold_coverage'] for x in rs),3)}  "
              f"泛化={sum(1 for x in rs if x['r5b_generic_loss'])}  空={sum(1 for x in rs if x['out_chars']==0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
