#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""压测：2000 次决策（固定 seed 从用例分布重采样），返回分位数。"""

from __future__ import annotations

import random
import statistics
import time
from typing import Any, Callable, Mapping

N = 2000
WARMUP = 100


def build_requests(cases: list[dict], n: int = N, seed: int = 20261123) -> list[dict]:
    rng = random.Random(seed)
    return [rng.choice(cases) for _ in range(n)]


def measure(decide: Callable[[Mapping[str, Any]], Any], requests: list[dict]) -> dict:
    for r in requests[:WARMUP]:
        decide(r)
    samples: list[float] = []
    for r in requests:
        t0 = time.perf_counter()
        decide(r)
        samples.append((time.perf_counter() - t0) * 1000.0)
    samples.sort()

    def pct(p: float) -> float:
        k = min(len(samples) - 1, max(0, int(round(p / 100.0 * (len(samples) - 1)))))
        return round(samples[k], 4)

    return {
        "n": len(samples),
        "mean_ms": round(statistics.fmean(samples), 4),
        "p50_ms": pct(50),
        "p95_ms": pct(95),
        "p99_ms": pct(99),
        "max_ms": round(samples[-1], 4),
    }
