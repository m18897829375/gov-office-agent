# -*- coding: utf-8 -*-
"""A/B 双组确定性评分器 v3（基于 score_agent_eval.py 扩展）。

同时读取：
  A 组 runs/agent-s3-v1/（v1 运行器产物）
  B 组 runs/agent-s3-v2/（v2 运行器产物，含 P0 措施 meta）
两组复用同一 score_one 评分函数（import 自 score_agent_eval，保证口径一致）。

产物：
  agent-score-v3.jsonl          逐条评分（含 id/group/run_class/r1..r8 等）
  agent-score-v3-summary.json   A/B 汇总 + 差值表 + 含/剔除 bad 两套 + 分片统计

p95 说明：自实现线性插值分位数（与 numpy 'linear'/inclusive 口径一致），
小样本时同样按 (n-1)*q 插值，勿按最近秩取值。
"""
import json
import statistics
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
DIR = Path(__file__).resolve().parent

# 复用 v1 评分函数，保证 A/B 口径完全一致
import score_agent_eval as base  # noqa: E402

GROUPS = {"a": DIR / "runs" / "agent-s3-v1", "b": DIR / "runs" / "agent-s3-v2"}

METRIC_KEYS = ["r1_decision_rate", "r3_org_recall_mean", "r4_person_recall_mean",
               "r7_gold_coverage_mean", "r8_num_traceable_mean", "items_cover_rate",
               "ghost_items", "ghost_total", "generic_loss_items", "empty_outputs",
               "steps_mean", "steps_p50", "steps_p95",
               "elapsed_mean", "elapsed_p50", "elapsed_p95"]


def pct(vals: list[float], q: float):
    """线性插值分位数（(n-1)*q 定位，numpy 'linear' 口径）。小样本同样插值。"""
    vals = sorted(vals)
    n = len(vals)
    if n == 0:
        return None
    if n == 1:
        return round(vals[0], 3)
    pos = (n - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, n - 1)
    frac = pos - lo
    return round(vals[lo] + (vals[hi] - vals[lo]) * frac, 3)


def mean_of(rows: list[dict], key: str):
    vals = [r[key] for r in rows if r.get(key) is not None]
    return round(statistics.mean(vals), 3) if vals else None


def group_stats(rows: list[dict]) -> dict:
    if not rows:
        return {"n": 0}
    n = len(rows)
    rc = {}
    for r in rows:
        rc[str(r.get("run_class") if r.get("run_class") is not None else "unknown")] = \
            rc.get(str(r.get("run_class") if r.get("run_class") is not None else "unknown"), 0) + 1
    steps = [r["steps"] or 0 for r in rows]
    elapsed = [r["elapsed_s"] or 0 for r in rows]
    return {
        "n": n,
        "run_class_dist": rc,
        "r1_decision_rate": round(sum(1 for r in rows if r["r1_decision"]) / n, 3),
        "r3_org_recall_mean": mean_of(rows, "r3_org_recall"),
        "r4_person_recall_mean": mean_of(rows, "r4_person_recall"),
        "r7_gold_coverage_mean": mean_of(rows, "r7_gold_coverage"),
        "r8_num_traceable_mean": mean_of(rows, "r8_num_traceable"),
        "items_cover_rate": round(
            sum(min(1.0, r["r2_items_out"] / max(1, r["r2_items_gold"])) for r in rows) / n, 3),
        "ghost_items": sum(1 for r in rows if r["r5_ghost_orgs"]),
        "ghost_total": sum(len(r["r5_ghost_orgs"]) for r in rows),
        "generic_loss_items": sum(1 for r in rows if r["r5b_generic_loss"]),
        "empty_outputs": sum(1 for r in rows if r["out_chars"] == 0),
        "steps_mean": round(statistics.mean(steps), 2),
        "steps_p50": pct(steps, 0.5),
        "steps_p95": pct(steps, 0.95),
        "elapsed_mean": round(statistics.mean(elapsed), 1),
        "elapsed_p50": pct(elapsed, 0.5),
        "elapsed_p95": pct(elapsed, 0.95),
    }


def diff_b_minus_a(a: dict, b: dict) -> dict:
    d = {}
    for k in METRIC_KEYS:
        va, vb = a.get(k), b.get(k)
        d[k] = round(vb - va, 3) if isinstance(va, (int, float)) and isinstance(vb, (int, float)) else None
    return d


def slice_stats(rows: list[dict], key: str) -> dict:
    out = {}
    groups = sorted({r.get(key) or "unknown" for r in rows})
    for g in groups:
        rs = [r for r in rows if (r.get(key) or "unknown") == g]
        if not rs:
            continue
        out[g] = {
            "n": len(rs),
            "r1_decision_rate": round(sum(1 for r in rs if r["r1_decision"]) / len(rs), 3),
            "r3_org_recall_mean": mean_of(rs, "r3_org_recall"),
            "r8_num_traceable_mean": mean_of(rs, "r8_num_traceable"),
            "empty_outputs": sum(1 for r in rs if r["out_chars"] == 0),
        }
    return out


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--items-file", default="s3-eval-set-v2.jsonl")
    ap.add_argument("--out-prefix", default="agent-score-v3")
    a = ap.parse_args()

    src = DIR / a.items_file
    items = {i["id"]: i for i in
             (json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip())}

    # 敏感性对照：eval-audit.json 中 bad 非空的条目
    audit_file = DIR / "eval-audit.json"
    bad_ids = []
    if audit_file.exists():
        audit = json.loads(audit_file.read_text("utf-8"))
        entries = audit.values() if isinstance(audit, dict) else audit
        bad_ids = [e["id"] for e in entries if e.get("bad")]

    rows = []
    for pid, it in sorted(items.items()):
        gold = it["expected"]["gold_answer"]
        material = it["input"]["documents"][0]["text"]
        for g, root in GROUPS.items():
            d = root / pid
            if not (d / "output.md").exists():
                continue
            out = (d / "output.md").read_text("utf-8").strip()
            meta = json.loads((d / "meta.json").read_text("utf-8")) \
                if (d / "meta.json").exists() else {}
            s = base.score_one(out, gold, material)
            s.update(id=pid, group=g,
                     run_class=meta.get("run_class"),
                     steps=meta.get("steps"), checks=meta.get("checks"),
                     elapsed_s=meta.get("elapsed_s"),
                     dedup_hits=meta.get("dedup_hits"),
                     gate_blocked_count=meta.get("gate_blocked_count"),
                     force_delivered=meta.get("force_delivered"),
                     difficulty=it.get("difficulty", "unknown"),
                     origin=it.get("origin", "daiyue"))
            rows.append(s)

    (DIR / f"{a.out_prefix}.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    rows_a = [r for r in rows if r["group"] == "a"]
    rows_b = [r for r in rows if r["group"] == "b"]

    def with_sensitivity(rs: list[dict]) -> dict:
        clean = [r for r in rs if r["id"] not in bad_ids]
        return {"all": group_stats(rs), "excl_bad": group_stats(clean)}

    sum_a, sum_b = with_sensitivity(rows_a), with_sensitivity(rows_b)
    summary = {
        "items_file": a.items_file,
        "groups": {"a": str(GROUPS["a"]), "b": str(GROUPS["b"])},
        "bad_ids": bad_ids,
        "percentile_note": "p50/p95 为线性插值分位数（(n-1)*q 定位，numpy 'linear' 口径）",
        "a": sum_a,
        "b": sum_b,
        "diff_b_minus_a": {
            "all": diff_b_minus_a(sum_a["all"], sum_b["all"]),
            "excl_bad": diff_b_minus_a(sum_a["excl_bad"], sum_b["excl_bad"]),
        },
        "slices": {
            "by_origin": {g: slice_stats(rs, "origin")
                          for g, rs in (("a", rows_a), ("b", rows_b))},
            "by_difficulty": {g: slice_stats(rs, "difficulty")
                              for g, rs in (("a", rows_a), ("b", rows_b))},
        },
    }
    (DIR / f"{a.out_prefix}-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"{'id':<14}{'组':>3}{'run_class':<15}{'步':>3}{'字':>6}{'R1':>4}{'单位':>7}"
          f"{'人':>6}{'重合':>7}{'数字':>6}{'编造':>5}{'泛化':>5}{'空':>4}")
    for r in rows:
        print(f"{r['id']:<14}{r['group']:>3}{(r['run_class'] or '-'):<15}{r['steps'] or 0:>3}"
              f"{r['out_chars']:>6}{'Y' if r['r1_decision'] else 'N':>4}"
              f"{(r['r3_org_recall'] if r['r3_org_recall'] is not None else -1):>7.2f}"
              f"{(r['r4_person_recall'] if r['r4_person_recall'] is not None else -1):>6.2f}"
              f"{r['r7_gold_coverage']:>7.3f}{r['r8_num_traceable']:>6.2f}"
              f"{len(r['r5_ghost_orgs']):>5}{'G' if r['r5b_generic_loss'] else '-':>5}"
              f"{'Y' if r['out_chars'] == 0 else '':>4}")

    print("\n===== 汇总（含 bad）=====")
    print(json.dumps({"a": sum_a["all"], "b": sum_b["all"],
                      "diff_b_minus_a": summary["diff_b_minus_a"]["all"]},
                     ensure_ascii=False, indent=2))
    print(f"\n===== 剔除 bad（{len(bad_ids)} 条: {', '.join(bad_ids)}）=====")
    print(json.dumps({"a": sum_a["excl_bad"], "b": sum_b["excl_bad"],
                      "diff_b_minus_a": summary["diff_b_minus_a"]["excl_bad"]},
                     ensure_ascii=False, indent=2))
    print("\n===== 分片 =====")
    print(json.dumps(summary["slices"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
