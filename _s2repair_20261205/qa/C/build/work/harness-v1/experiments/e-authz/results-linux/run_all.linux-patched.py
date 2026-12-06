#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四臂跑批：覆盖率 + 三轮延迟 + 指纹/映射成本。

用法：
  python run_all.py --arms builtin,casbin --rounds 3
  python run_all.py --arms opa --opa-url http://127.0.0.1:8181 --rounds 3
  python run_all.py --arms openfga --fga-url http://127.0.0.1:8080 --rounds 3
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
sys.path.insert(0, str(HERE / "arms"))

import loadgen  # noqa: E402

CASES = HERE / "cases.json"
RESULTS = HERE / "results"


def load_cases() -> list[dict]:
    return json.loads(CASES.read_text(encoding="utf-8"))["cases"]


def build_arm(name: str, args, cases: list[dict]):
    if name == "builtin":
        from builtin_arm import BuiltinArm
        return BuiltinArm()
    if name == "casbin":
        from casbin_arm import CasbinArm
        return CasbinArm()
    if name == "opa":
        from opa_arm import OpaArm
        arm = OpaArm(args.opa_url)
        return arm
    if name == "openfga":
        from openfga_arm import OpenFgaArm
        arm = OpenFgaArm(args.fga_url)
        arm.setup(cases)
        return arm
    raise SystemExit(f"unknown arm: {name}")


def coverage(arm, cases: list[dict]) -> dict:
    ok, unsupported, wrong = 0, [], []
    for c in cases:
        try:
            verdict, rule = arm.decide(c)
        except Exception as exc:  # noqa: BLE001
            unsupported.append({"id": c["id"], "error": f"{type(exc).__name__}: {exc}"})
            continue
        want = c["expect"]["verdict"]
        if verdict == want:
            ok += 1
        else:
            wrong.append({"id": c["id"], "want": want, "got": verdict, "rule": rule,
                          "subject": c["subject"], "tool": c["tool"], "egress": c["egress"]})
    total = len(cases)
    return {
        "total": total,
        "correct": ok,
        "rate": round(ok / total, 4) if total else 0.0,
        "wrong": wrong,
        "unsupported": unsupported,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arms", default="builtin,casbin")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--n", type=int, default=loadgen.N)
    ap.add_argument("--opa-url", default="http://127.0.0.1:8181")
    ap.add_argument("--fga-url", default="http://127.0.0.1:8080")
    args = ap.parse_args()

    cases = load_cases()
    names = [n.strip() for n in args.arms.split(",") if n.strip()]
    RESULTS.mkdir(parents=True, exist_ok=True)
    out: dict = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                 "n_per_round": args.n, "rounds": args.rounds, "arms": {}}

    for name in names:
        print(f"\n=== arm {name} ===")
        try:
            arm = build_arm(name, args, cases)
        except Exception as exc:  # noqa: BLE001
            print(f"  UNAVAILABLE: {type(exc).__name__}: {exc}")
            out["arms"][name] = {"status": "unavailable", "error": f"{type(exc).__name__}: {exc}"}
            continue

        if name == "opa":  # LINUX-RUNNER-PATCH: 仅补指纹，不影响裁决/延迟
            import hashlib
            _r = HERE / "policy" / "opa.rego"
            if _r.is_file():
                arm.set_fingerprint("sha256:" + hashlib.sha256(_r.read_bytes()).hexdigest())
        cov = coverage(arm, cases)
        print(f"  coverage {cov['correct']}/{cov['total']} = {cov['rate']:.4f}"
              + (f" (wrong {len(cov['wrong'])})" if cov["wrong"] else ""))

        rounds = []
        reqs = loadgen.build_requests(cases, n=args.n)
        try:  # LINUX-RUNNER-PATCH: 单臂失败不拖垮其它臂
            for i in range(args.rounds):
                lat = loadgen.measure(arm.decide, reqs)
                rounds.append(lat)
                print(f"  round {i+1}: p50 {lat['p50_ms']} ms  p95 {lat['p95_ms']} ms  p99 {lat['p99_ms']} ms")
        except Exception as exc:  # noqa: BLE001
            print(f"  ARM ERROR: {type(exc).__name__}: {exc}")
            out["arms"][name] = {"status": "error", "error": f"{type(exc).__name__}: {exc}", "coverage": cov}
            continue

        def med(key: str) -> float:
            return round(statistics.median(r[key] for r in rounds), 4)

        entry = {
            "status": "ok",
            "kind": getattr(arm, "kind", "?"),
            "version": arm.version(),
            "fingerprint": arm.fingerprint(),
            "coverage": cov,
            "latency_rounds": rounds,
            "latency_median": {k: med(k) for k in ("p50_ms", "p95_ms", "p99_ms", "mean_ms")},
        }
        cost = getattr(arm, "mapping_cost", None)
        if callable(cost):
            entry["mapping_cost"] = cost()
        out["arms"][name] = entry
        try:
            arm.close()
        except Exception:  # noqa: BLE001
            pass

    (RESULTS / f"run-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    (RESULTS / "results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== summary ===")
    for name, e in out["arms"].items():
        if e["status"] != "ok":
            print(f"{name:10s} UNAVAILABLE")
            continue
        m = e["latency_median"]
        print(f"{name:10s} cov={e['coverage']['rate']:.3f} p50={m['p50_ms']:8.3f} "
              f"p95={m['p95_ms']:8.3f} p99={m['p99_ms']:8.3f} fp={str(e['fingerprint'])[:26]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
