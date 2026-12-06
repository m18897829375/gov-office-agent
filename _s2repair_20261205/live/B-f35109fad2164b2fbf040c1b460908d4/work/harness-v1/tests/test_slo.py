#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""系统层 SLO 单测（T19）。

覆盖点：
- 最近秩分位口径；
- mock / 无延迟 / 疑似 mock 三条"不适用"路径（**不得让 mock 误报 SLO 失败**）；
- 真实延迟下的超标与 `enforce=false` 降级；
- gate 集成：mock 预测集不应因 SLO 判 FAIL，报告需出现"系统级"小节。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "eval"
if str(EVAL) not in sys.path:
    sys.path.insert(0, str(EVAL))

import gate  # noqa: E402
import slo  # noqa: E402

# 与 gate 同一套三级回退（AGENT_EVAL_ROOT → 同级 → deploy/bundle/tree），
# 不再硬编码 `REPO / "agent-eval-v1"`；回退链全不可用时下面的 skipif 照旧 skip（fail-closed）。
PERFECT = (
    gate.resolve_agent_eval_root() / "runs" / "20261123-203109-mock_perfect-verify" / "raw.jsonl"
)


def _write_predictions(tmp_path: Path, rows: list[dict], provider: str | None) -> Path:
    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True, exist_ok=True)
    path = run_dir / "raw.jsonl"
    path.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8"
    )
    if provider is not None:
        (run_dir / "config.json").write_text(
            json.dumps({"provider": provider}, ensure_ascii=False), encoding="utf-8"
        )
    return path


def test_percentile_nearest_rank() -> None:
    values = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    assert slo.percentile(values, 0.50) == 50
    assert slo.percentile(values, 0.95) == 100  # ceil(0.95*10)-1 = 9
    assert slo.percentile(values, 0.99) == 100
    assert slo.percentile([], 0.5) is None
    assert slo.percentile([7], 0.5) == 7


def test_compute_mock_provider_not_applicable(tmp_path: Path) -> None:
    preds = _write_predictions(
        tmp_path, [{"id": "a", "scenario": "policy_qa", "latency_ms": 0}], provider="mock:perfect"
    )
    obs = slo.compute(preds)
    assert obs["applicable"] is False
    assert "mock_provider" in obs["inapplicable_reason"]
    verdict = slo.evaluate(obs, {"enforce": True, "p95_ms_max": 1.0})
    assert verdict["passed"] is True  # 不适用 → 绝不产生 FAIL
    assert verdict["violations"] == []
    assert any("SLO 未评估" in w for w in verdict["warnings"])


def test_compute_missing_latency_field(tmp_path: Path) -> None:
    preds = _write_predictions(
        tmp_path,
        [{"id": "a", "scenario": "policy_qa"}, {"id": "b", "scenario": "proofread"}],
        provider="vllm",
    )
    obs = slo.compute(preds)
    assert obs["applicable"] is False
    assert obs["inapplicable_reason"] == "no_latency_field"
    assert obs["missing_latency"] == 2


def test_compute_no_latency_and_no_provider_still_no_latency_field(tmp_path: Path) -> None:
    # 有记录但全部缺 latency_ms，且没有 config.json：必须报 no_latency_field，
    # 不能误报 no_records（"有没有记录"和"有没有延迟字段"是两件事）。
    preds = _write_predictions(
        tmp_path, [{"id": str(i), "scenario": "policy_qa"} for i in range(5)], provider=None
    )
    obs = slo.compute(preds)
    assert obs["records"] == 5
    assert obs["applicable"] is False
    assert obs["inapplicable_reason"] == "no_latency_field"


def test_compute_empty_records(tmp_path: Path) -> None:
    preds = _write_predictions(tmp_path, [], provider=None)
    obs = slo.compute(preds)
    assert obs["applicable"] is False
    assert obs["inapplicable_reason"] == "no_records"


def test_compute_suspected_mock_without_provider(tmp_path: Path) -> None:
    preds = _write_predictions(
        tmp_path,
        [{"id": str(i), "scenario": "policy_qa", "latency_ms": 1} for i in range(10)],
        provider=None,
    )
    obs = slo.compute(preds)
    assert obs["applicable"] is False
    assert obs["inapplicable_reason"].startswith("suspected_mock")


def test_compute_real_latency_and_evaluate_pass(tmp_path: Path) -> None:
    rows = [
        {"id": str(i), "scenario": "policy_qa", "latency_ms": 100 + i * 10, "error": None}
        for i in range(20)
    ]
    preds = _write_predictions(tmp_path, rows, provider="vllm")
    obs = slo.compute(preds)
    assert obs["applicable"] is True
    assert obs["latency_ms"]["p95"] == 280  # ceil(0.95*20)-1 = 18 → 100+18*10
    verdict = slo.evaluate(obs, {"enforce": True, "p95_ms_max": 8000, "p99_ms_max": 12000})
    assert verdict["passed"] is True


def test_evaluate_violations_and_enforce_off(tmp_path: Path) -> None:
    rows = [
        {"id": str(i), "scenario": "policy_qa", "latency_ms": 9000, "error": "timeout" if i < 5 else None}
        for i in range(20)
    ]
    preds = _write_predictions(tmp_path, rows, provider="vllm")
    obs = slo.compute(preds)
    strict = slo.evaluate(obs, {"enforce": True, "p95_ms_max": 8000, "p99_ms_max": 12000, "error_rate_max": 0.02})
    assert strict["passed"] is False
    assert any("p95" in v for v in strict["violations"])
    assert any("error_rate" in v for v in strict["violations"])

    soft = slo.evaluate(obs, {"enforce": False, "p95_ms_max": 8000, "p99_ms_max": 12000, "error_rate_max": 0.02})
    assert soft["passed"] is True
    assert soft["violations"] == []
    assert len(soft["warnings"]) >= 2


def test_decide_appends_slo_violation_as_reason() -> None:
    cfg = {
        "hard": {"format_min_pass_rate": 1.0, "unknown_prediction_max": 0},
        "soft": {"pass_rate_floor": {}, "sigma_band": 0.0},
    }
    summary = {"per_scenario": {}, "totals": {"n": 0, "passed": 0, "pass_rate": 0.0}}
    slo_payload = {
        "applicable": True,
        "verdict": {"passed": False, "violations": ["SLO p95=9000.0 ms > 8000.0 ms"], "warnings": []},
    }
    decision = gate.decide(
        summary=summary,
        red=[],
        fmt={"pass_rate": 1.0, "failed": [], "checks": 0},
        traj=None,
        unknown=[],
        record_errors=0,
        cfg=cfg,
        slo=slo_payload,
    )
    assert decision["passed"] is False
    assert "SLO p95" in decision["top_reason"]


@pytest.mark.skipif(not PERFECT.is_file(), reason="agent-eval-v1 mock run 不存在")
def test_gate_mock_predictions_do_not_fail_on_slo(tmp_path: Path) -> None:
    args = gate.build_parser().parse_args(
        [
            "--predictions",
            str(PERFECT),
            "--out",
            str(tmp_path / "out"),
            "--suite",
            "full",
            "--quiet",
        ]
    )
    payload = gate.run(args)
    slo_section = (payload.get("results") or {}).get("slo")
    assert slo_section is not None
    assert slo_section["applicable"] is False
    assert payload["gate"]["passed"] is True
    md = gate.render_markdown(payload)
    assert "系统级（SLO）" in md
    assert "不适用" in md
