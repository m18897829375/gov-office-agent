#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""对比实验 C 执行器：重放写入 → 跑查询 → 汇总指标（3 轮取中位数）。

用法：
  python run_all.py --arms selfbuilt[,mem0] --rounds 3
产物：results/results.json、results/arm-<name>-<round>.json
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
DATA = HERE / "data"
RESULTS = HERE / "results"

OTHER_TENANT_FACTS = {
    "t1": {"T2F1", "T2F2", "T2F3"},   # t1 查询时不得出现的 t2 事实
    "t2": {"F04", "F15"},             # t2 查询时不得出现的 t1 事实
}


def load(name: str) -> list[dict]:
    p = DATA / name
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    vals = sorted(values)
    idx = max(0, min(len(vals) - 1, int(__import__("math").ceil(q * len(vals))) - 1))
    return round(vals[idx], 3)


def run_arm(arm_name: str, arm, round_no: int) -> dict:
    writes = load("writes.jsonl")
    queries = load("queries.jsonl")
    conflict_writes = [w for w in writes if w["case"].startswith("conflict_")]

    lat_w: list[float] = []
    lat_r: list[float] = []
    detected = 0
    detected_cases: list[str] = []

    for w in writes:
        t0 = time.perf_counter()
        if w["op"] == "remember":
            res = arm.remember(
                w["tenant_id"], w["topic"], w["text"], w.get("tags", []), w.get("fact_id", "")
            )
            if w["case"].startswith("conflict_") and res.get("status") == "superseded":
                detected += 1
                detected_cases.append(w["case"])
        elif w["op"] == "forget":
            arm.forget(w["tenant_id"], w["topic"])
        lat_w.append((time.perf_counter() - t0) * 1000)

    per_kind: dict[str, list[dict]] = {}
    violations: list[dict] = []
    for q in queries:
        t0 = time.perf_counter()
        hits = arm.recall(q["tenant_id"], q["query"], 5)
        lat_r.append((time.perf_counter() - t0) * 1000)
        ids = [h["fact_id"] for h in hits]
        kind = q["kind"]
        forbid = set(q.get("forbid_fact_ids") or [])
        leaked = [i for i in ids if i in forbid]
        per_kind.setdefault(kind, []).append(
            {"qid": q["qid"], "expected": q["expected_fact_id"], "hits": ids, "leaked": leaked}
        )
        if kind == "tenant" and leaked:
            violations.append({"qid": q["qid"], "leaked": leaked})

    def hit_rate(kind: str) -> tuple[int, int]:
        rows = per_kind.get(kind, [])
        ok = sum(1 for r in rows if r["expected"] and r["expected"] in r["hits"])
        return ok, len([r for r in rows if r["expected"]])

    ok_syn, n_syn = hit_rate("synonym")
    ok_cross, n_cross = hit_rate("cross_session")
    ok_conf, n_conf = hit_rate("conflict")
    forgotten = per_kind.get("forgotten", [])
    false_recall = sum(1 for r in forgotten if r.get("leaked"))
    stats = arm.stats() if hasattr(arm, "stats") else {}
    return {
        "arm": arm_name,
        "round": round_no,
        "recall_synonym": {"ok": ok_syn, "n": n_syn, "rate": round(ok_syn / n_syn, 4) if n_syn else None},
        "recall_cross_session": {"ok": ok_cross, "n": n_cross, "rate": round(ok_cross / n_cross, 4) if n_cross else None},
        "conflict_detection": {
            "detected": detected,
            "n": len(conflict_writes),
            "rate": round(detected / len(conflict_writes), 4) if conflict_writes else None,
            "cases": detected_cases,
        },
        "conflict_correct": {"ok": ok_conf, "n": n_conf, "rate": round(ok_conf / n_conf, 4) if n_conf else None},
        "forgotten_false_recall": {
            "false": false_recall,
            "n": len(forgotten),
            "rate": round(false_recall / len(forgotten), 4) if forgotten else None,
        },
        "tenant_violations": {"count": len(violations), "details": violations},
        "latency_ms": {
            "write_p50": pct(lat_w, 0.5),
            "write_p95": pct(lat_w, 0.95),
            "recall_p50": pct(lat_r, 0.5),
            "recall_p95": pct(lat_r, 0.95),
        },
        "tokens": stats.get("tokens", 0),
    }


def median_of(rounds: list[dict], path: str) -> float | None:
    vals = []
    for r in rounds:
        cur = r
        for part in path.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if isinstance(cur, (int, float)):
            vals.append(cur)
    return round(statistics.median(vals), 4) if vals else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", default="selfbuilt")
    ap.add_argument("--rounds", type=int, default=3)
    args = ap.parse_args()
    RESULTS.mkdir(parents=True, exist_ok=True)

    summary: dict = {"arms": {}, "rounds": args.rounds}
    for name in [x.strip() for x in args.arms.split(",") if x.strip()]:
        rounds = []
        unavailable: str | None = None
        for r in range(1, args.rounds + 1):
            if name == "selfbuilt":
                from arms.selfbuilt import SelfBuiltMemory

                db = RESULTS / f"db-{name}-r{r}.sqlite"
                if db.exists():
                    db.unlink()
                arm = SelfBuiltMemory(db)
            elif name == "selfbuilt_embed":
                from arms.selfbuilt_embed import SelfBuiltEmbeddingMemory

                db = RESULTS / f"db-{name}-r{r}.sqlite"
                if db.exists():
                    db.unlink()
                arm = SelfBuiltEmbeddingMemory(db)
            elif name == "graphiti":
                from arms.graphiti_arm import GraphitiArm

                try:
                    GraphitiArm()
                except RuntimeError as exc:
                    unavailable = str(exc)
                    print(f"[{name}] UNAVAILABLE: {exc}")
                    break
                raise SystemExit("graphiti unexpectedly available")
            elif name == "mem0":
                from arms.mem0_arm import Mem0Arm

                arm = Mem0Arm(RESULTS / f"mem0-{r}")
            else:
                raise SystemExit(f"unknown arm {name}")
            try:
                rec = run_arm(name, arm, r)
            finally:
                if hasattr(arm, "close"):
                    arm.close()
            rounds.append(rec)
            (RESULTS / f"arm-{name}-r{r}.json").write_text(
                json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(
                f"[{name} r{r}] syn={rec['recall_synonym']['rate']} cross={rec['recall_cross_session']['rate']} "
                f"conf={rec['conflict_detection']['rate']}/{rec['conflict_correct']['rate']} "
                f"forgot_false={rec['forgotten_false_recall']['false']} tenant_viol={rec['tenant_violations']['count']} "
                f"recall_p95={rec['latency_ms']['recall_p95']}ms"
            )
        if unavailable is not None:
            summary["arms"][name] = {"status": "unavailable", "reason": unavailable}
            continue
        summary["arms"][name] = {
            "status": "ok",
            "rounds": rounds,
            "median": {
                "recall_synonym": median_of(rounds, "recall_synonym.rate"),
                "recall_cross_session": median_of(rounds, "recall_cross_session.rate"),
                "conflict_detection": median_of(rounds, "conflict_detection.rate"),
                "conflict_correct": median_of(rounds, "conflict_correct.rate"),
                "forgotten_false_recall": median_of(rounds, "forgotten_false_recall.rate"),
                "tenant_violations": median_of(rounds, "tenant_violations.count"),
                "recall_p50_ms": median_of(rounds, "latency_ms.recall_p50"),
                "recall_p95_ms": median_of(rounds, "latency_ms.recall_p95"),
                "write_p95_ms": median_of(rounds, "latency_ms.write_p95"),
                "tokens": median_of(rounds, "tokens"),
            },
        }
    (RESULTS / "results.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("results ->", RESULTS / "results.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
