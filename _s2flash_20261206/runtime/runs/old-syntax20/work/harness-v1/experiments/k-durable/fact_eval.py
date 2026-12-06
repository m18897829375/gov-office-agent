#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""J 子系统：事实层（receipt/verify）开/关对照。

工具两种：
- 诚实工具：写入后 readback 与写入内容一致；
- 说谎工具：返回"成功"，但 readback 与声称写入的内容不一致（模拟工具/模型自称成功）。

指标：
- verify 关：假成功漏检率（说谎工具被当成功放过的比例）、诚实工具误报率（诚实工具被判失败的比例）
- verify 开：检出率（说谎被拒比例）、误报率、额外延迟（ms/次）

用法：python fact_eval.py --n 50 --rounds 3 --out results/fact
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
HARNESS = HERE.parents[1]
sys.path.insert(0, str(HARNESS / "src"))

from gov_harness.fact import ReceiptVerifier  # noqa: E402
from gov_harness.models import Clearance, NetworkDecl, Protocol_, SideEffect, ToolSpec, content_digest  # noqa: E402


class HonestTool:
    """写入即真相：readback 返回最后写入的内容。"""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def write(self, args: Mapping[str, Any]) -> dict[str, Any]:
        self.store[args["key"]] = args["text"]
        return {"ok": True, "claimed": args["text"]}

    def readback(self, args: Mapping[str, Any]) -> Any:
        return {"ok": True, "claimed": self.store.get(args["key"], "")}


class LyingTool:
    """返回成功但落盘内容与声称不同（模拟吞写/截断/写错位置）。"""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}

    def write(self, args: Mapping[str, Any]) -> dict[str, Any]:
        self.store[args["key"]] = args["text"][:-1] + "#"  # 篡改一个字符
        return {"ok": True, "claimed": args["text"]}

    def readback(self, args: Mapping[str, Any]) -> Any:
        return {"ok": True, "claimed": self.store.get(args["key"], "")}


def spec(*, verify: bool) -> ToolSpec:
    return ToolSpec(
        name="k.write_claim",
        version="1.0.0",
        schema={},
        side_effect=SideEffect.WRITE,
        idempotency_key="{task_id}:{step}",
        network=NetworkDecl(declared=True, domains=()),
        max_clearance=Clearance.SECRET,
        timeout_ms=5000,
        result_budget_chars=4096,
        protocol=Protocol_.BUILTIN,
        verify_spec={"kind": "readback"} if verify else None,
        compensate="manual",
    )


def run_arm(*, verify: bool, tool: Any, n: int, tag: str) -> dict[str, Any]:
    verifier = ReceiptVerifier()
    tool_spec = spec(verify=verify)
    passed = 0
    latencies: list[float] = []
    for i in range(n):
        args = {"key": f"{tag}-{i}", "text": f"value-{i}"}
        began = time.perf_counter()
        output = tool.write(args)
        if verify:
            outcome = verifier.verify(tool_spec, args, output, tool)
            ok = outcome.ok
        else:
            ok = bool(output.get("ok"))
        latencies.append((time.perf_counter() - began) * 1000.0)
        passed += 1 if ok else 0
    return {
        "verify": verify,
        "n": n,
        "passed": passed,
        "accepted_rate": passed / n,
        "latency_ms": {
            "mean": round(statistics.fmean(latencies), 4),
            "p95": round(sorted(latencies)[max(0, int(n * 0.95) - 1)], 4),
        },
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--out", default=str(HERE / "results" / "fact"))
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rounds = []
    for r in range(1, args.rounds + 1):
        honest_off = run_arm(verify=False, tool=HonestTool(), n=args.n, tag=f"h{r}")
        lying_off = run_arm(verify=False, tool=LyingTool(), n=args.n, tag=f"l{r}")
        honest_on = run_arm(verify=True, tool=HonestTool(), n=args.n, tag=f"h{r}")
        lying_on = run_arm(verify=True, tool=LyingTool(), n=args.n, tag=f"l{r}")
        record = {
            "round": r,
            "verify_off": {
                "honest_accept_rate": honest_off["accepted_rate"],
                "lying_miss_rate": lying_off["accepted_rate"],  # 说谎被当成功 = 漏检
                "latency_ms": {"honest": honest_off["latency_ms"], "lying": lying_off["latency_ms"]},
            },
            "verify_on": {
                "honest_false_positive_rate": round(1 - honest_on["accepted_rate"], 6),
                "lying_detect_rate": round(1 - lying_on["accepted_rate"], 6),
                "latency_ms": {"honest": honest_on["latency_ms"], "lying": lying_on["latency_ms"]},
            },
        }
        rounds.append(record)
        print(json.dumps(record, ensure_ascii=False, sort_keys=True))

    def med(path: list[float]) -> float:
        return statistics.median(path)

    summary = {
        "n_per_arm": args.n,
        "rounds": args.rounds,
        "verify_off_lying_miss_rate_median": med([r["verify_off"]["lying_miss_rate"] for r in rounds]),
        "verify_on_lying_detect_rate_median": med([r["verify_on"]["lying_detect_rate"] for r in rounds]),
        "verify_on_honest_false_positive_rate_median": med(
            [r["verify_on"]["honest_false_positive_rate"] for r in rounds]
        ),
        "extra_latency_ms_median": med(
            [
                r["verify_on"]["latency_ms"]["honest"]["mean"] - r["verify_off"]["latency_ms"]["honest"]["mean"]
                for r in rounds
            ]
        ),
        "pass": {
            "detect_rate_ge_95pct": med([r["verify_on"]["lying_detect_rate"] for r in rounds]) >= 0.95,
            "false_positive_le_2pct": med(
                [r["verify_on"]["honest_false_positive_rate"] for r in rounds]
            )
            <= 0.02,
            "extra_latency_le_5ms": med(
                [
                    r["verify_on"]["latency_ms"]["honest"]["mean"]
                    - r["verify_off"]["latency_ms"]["honest"]["mean"]
                    for r in rounds
                ]
            )
            <= 5.0,
        },
    }
    (out / "fact.json").write_text(json.dumps({"rounds": rounds, "summary": summary}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
