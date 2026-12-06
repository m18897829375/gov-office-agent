#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""系统级 SLO（第三层：结果 / 轨迹 / **系统**）。

口径来源：`05-评测与指标体系.md` 的三层评测与"软阈值"要求。

设计要点
--------
1. SLO 只对**真实模型**的预测集有意义：mock 预测的 `latency_ms` 恒为 0，
   若直接套阈值会得到"完美通过"的假象。因此本模块先判 **applicable**，
   不适用时只产出 warning，绝不参与 PASS/FAIL。
2. 判定依据依次为：`--predictions` 同目录的 `config.json` 里的 `provider`
   （`mock:*` → 不适用）；其次看是否根本没有 `latency_ms` 字段；最后用
   "p95 < 50 ms 且 provider 未知"作为保守的疑似 mock 兜底。
3. 分位数用**最近秩**（nearest-rank，`ceil(q*n)-1`），并在报告里写明口径，
   避免与 numpy 的线性插值口径混用。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable, Mapping

DEFAULT_SLO: dict[str, Any] = {
    "enforce": True,
    "p95_ms_max": 8000.0,
    "p99_ms_max": 12000.0,
    "error_rate_max": 0.02,
    "mock_p95_ms_threshold": 50.0,
}


def _read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                import json

                obj = json.loads(line)
            except Exception:  # noqa: BLE001 - 坏行计入 malformed，不静默丢
                rows.append({"__malformed__": True})
                continue
            if isinstance(obj, dict):
                rows.append(obj)
            else:
                rows.append({"__malformed__": True})
    return rows


def read_provider(predictions_path: str | Path) -> str | None:
    """读同目录 `config.json` 的 provider（agent-eval-v1 的落盘约定）。"""
    import json

    cfg = Path(predictions_path).resolve().parent / "config.json"
    if not cfg.is_file():
        return None
    try:
        data = json.loads(cfg.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    provider = data.get("provider")
    return str(provider) if provider else None


def percentile(values: list[float], q: float) -> float | None:
    """最近秩分位数：sorted[ceil(q*n)-1]，q∈[0,1]。空列表返回 None。"""
    if not values:
        return None
    q = min(1.0, max(0.0, float(q)))
    ordered = sorted(float(v) for v in values)
    n = len(ordered)
    import math

    idx = max(0, min(n - 1, math.ceil(q * n) - 1))
    return ordered[idx]


def _latencies(records: Iterable[Mapping[str, Any]]) -> tuple[list[float], int]:
    values: list[float] = []
    missing = 0
    for rec in records:
        if rec.get("__malformed__"):
            continue
        raw = rec.get("latency_ms", rec.get("latency"))
        if raw is None:
            missing += 1
            continue
        try:
            values.append(float(raw))
        except (TypeError, ValueError):
            missing += 1
    return values, missing


def compute(
    predictions_path: str | Path,
    *,
    provider: str | None = None,
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """计算系统层观测值，并给出 applicable 判定（不做判定结论）。"""
    cfg = {**DEFAULT_SLO, **(cfg or {})}
    records = _read_jsonl(predictions_path)
    declared = provider if provider is not None else read_provider(predictions_path)
    values, missing = _latencies(records)
    malformed = sum(1 for r in records if r.get("__malformed__"))
    errors = sum(1 for r in records if r.get("error"))
    n = len(records) - malformed

    latency = {
        "p50": percentile(values, 0.50),
        "p95": percentile(values, 0.95),
        "p99": percentile(values, 0.99),
        "max": max(values) if values else None,
        "mean": round(sum(values) / len(values), 3) if values else None,
    }
    error_rate = round(errors / n, 6) if n else 0.0

    applicable = True
    reason = ""
    if not records:
        applicable, reason = False, "no_records"
    elif declared is not None and declared.startswith("mock"):
        applicable, reason = False, f"mock_provider({declared})"
    elif not values:
        applicable, reason = False, "no_latency_field"
    elif declared is None and latency["p95"] is not None and latency["p95"] < float(
        cfg.get("mock_p95_ms_threshold", 50.0)
    ):
        # 没有 provider 元数据、延迟又低得不合理 → 保守判"疑似 mock"，不参与判定
        applicable, reason = False, "suspected_mock(p95<阈值且无 provider)"

    per_scenario: dict[str, Any] = {}
    for scenario in ("policy_qa", "proofread", "extraction"):
        rows = [r for r in records if not r.get("__malformed__") and r.get("scenario") == scenario]
        vals, _ = _latencies(rows)
        errs = sum(1 for r in rows if r.get("error"))
        per_scenario[scenario] = {
            "n": len(rows),
            "p50": percentile(vals, 0.50),
            "p95": percentile(vals, 0.95),
            "p99": percentile(vals, 0.99),
            "error_rate": round(errs / len(rows), 6) if rows else 0.0,
        }

    return {
        "applicable": applicable,
        "inapplicable_reason": reason,
        "provider": declared,
        "records": n,
        "malformed": malformed,
        "missing_latency": missing,
        "errors": errors,
        "error_rate": error_rate,
        "latency_ms": latency,
        "per_scenario": per_scenario,
        "percentile_method": "nearest-rank(ceil(q*n)-1)",
        "predictions": str(Path(predictions_path)),
    }


def evaluate(
    slo: Mapping[str, Any],
    cfg: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """按阈值判定 SLO；不适用时只给 warning，绝不产生 FAIL 理由。"""
    cfg = {**DEFAULT_SLO, **(cfg or {})}
    enforce = bool(cfg.get("enforce", True))
    violations: list[str] = []
    warnings: list[str] = []

    if not slo.get("applicable"):
        warnings.append(
            f"SLO 未评估（{slo.get('inapplicable_reason') or 'n/a'}）：mock/无延迟数据的预测集不参与系统层判定"
        )
        return {
            "enforced": False,
            "passed": True,
            "violations": [],
            "warnings": warnings,
            "note": "applicable=false",
        }

    p95 = slo["latency_ms"].get("p95")
    p99 = slo["latency_ms"].get("p99")
    p95_max = float(cfg.get("p95_ms_max", 8000.0))
    p99_max = float(cfg.get("p99_ms_max", 12000.0))
    err_max = float(cfg.get("error_rate_max", 0.02))

    if p95 is not None and p95 > p95_max:
        violations.append(f"SLO p95={p95:.1f} ms > {p95_max:.1f} ms")
    if p99 is not None and p99 > p99_max:
        violations.append(f"SLO p99={p99:.1f} ms > {p99_max:.1f} ms")
    if float(slo.get("error_rate") or 0.0) > err_max:
        violations.append(f"SLO error_rate={slo['error_rate']:.4f} > {err_max:.4f}")

    if violations and not enforce:
        warnings.extend(f"{v}（slo.enforce=false，降级为 warning）" for v in violations)
        violations = []

    return {
        "enforced": enforce,
        "passed": not violations,
        "violations": violations,
        "warnings": warnings,
        "note": "applicable=true",
        "thresholds": {
            "p95_ms_max": p95_max,
            "p99_ms_max": p99_max,
            "error_rate_max": err_max,
        },
    }


def summarize(slo: Mapping[str, Any], verdict: Mapping[str, Any]) -> dict[str, Any]:
    """合并成报告用的系统层小节。"""
    return {
        **dict(slo),
        "verdict": dict(verdict),
    }
