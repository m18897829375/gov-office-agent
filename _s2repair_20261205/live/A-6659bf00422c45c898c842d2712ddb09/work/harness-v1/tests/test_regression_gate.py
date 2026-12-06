"""`tools/regression_gate.py`：升级门禁的只读组件测试（不在测试里嵌套跑全量 pytest）。"""

from __future__ import annotations

import json
from pathlib import Path

from tools import regression_gate as rg

REPO = Path(__file__).resolve().parents[1]


def test_parity_compile_time_consistency() -> None:
    result = rg.check_parity(REPO)
    assert result["ok"] is True, result.get("problems")
    assert result["committed_matches_recompiled"] is True
    assert result["policy_fingerprint"].startswith("sha256:")
    assert result["policy_fingerprint"] == result["engine_fingerprint"]
    # 本机无 opa：门禁必须明确记录这一事实，不能假装跑过 OPA parity
    assert result["opa_available"] is False
    assert result["mode"] == "compile_time_consistency"


def test_permanent_regressions_15_of_15() -> None:
    result = rg.check_permanent_regressions(REPO)
    assert result["ok"] is True, result["detail"]
    assert (result["passed"], result["total"]) == (15, 15)


def test_s3_regression_set_structure_27_rows() -> None:
    result = rg.check_s3_regression_set()
    assert result["ok"] is True, result["errors"]
    assert result["rows"] == 27
    assert result["unique_ids"] == 24
    assert result["mode"] == "structure_and_reference_only"
    # 只读历史资产：1 条自然语言口径断言（s3-dc-0024）不可被 Python 解析，登记为 warning
    assert result["assert_metrics_parseable"] == 26
    assert len(result["non_python_assert_metrics"]) == 1
    assert "s3-dc-0024" in result["non_python_assert_metrics"][0]
    assert any("not Python-parseable" in w for w in result["warnings"])


def test_s3_regression_set_rejects_wrong_row_count(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    row = {
        "id": "s3-x",
        "source_run": "run",
        "failure_type": "loop",
        "trajectory_ref": "runs/x/trajectory.json",
        "expected_behavior": "x",
        "assert_metric": "run_class != loop_exhausted",
        "note": "x",
    }
    path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    result = rg.check_s3_regression_set(path, dataset_path=None, expected_rows=27)
    assert result["ok"] is False
    assert any("expected 27 rows" in e for e in result["errors"])


def test_s3_regression_set_rejects_broken_metrics(tmp_path: Path) -> None:
    path = tmp_path / "cases.jsonl"
    rows = []
    for idx in range(10):
        rows.append(
            {
                "id": f"s3-{idx}",
                "source_run": "run",
                "failure_type": "loop",
                "trajectory_ref": "runs/x/trajectory.json",
                "expected_behavior": "x",
                "assert_metric": "len(",
                "note": "x",
            }
        )
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    result = rg.check_s3_regression_set(path, dataset_path=None, expected_rows=10)
    assert result["ok"] is False
    assert any("parse ratio" in e for e in result["errors"])


def test_validate_metric_whitelist() -> None:
    ok, reason = rg.validate_metric(
        "r5b_generic_loss == false and (r3_answerable_recall is None or r3_answerable_recall >= 0.9)"
    )
    assert ok is True, reason
    ok, reason = rg.validate_metric("run_class != loop_exhausted")
    assert ok is True, reason
    ok, reason = rg.validate_metric("__import__('os').system('echo pwn')")
    assert ok is False
    assert reason == "forbidden call"
    ok, reason = rg.validate_metric("(lambda: 1)()")
    assert ok is False


def test_gate_without_pytest_passes_and_times_itself() -> None:
    summary = rg.run_gate(REPO, include_pytest=False)
    assert summary["ok"] is True, [s for s in summary["steps"] if not s["ok"]]
    assert summary["status"] == "PASS"
    assert [s["name"] for s in summary["steps"]] == [
        "parity",
        "permanent_regressions",
        "s3_regression_set",
    ]
    assert summary["duration_s"] >= 0
    assert all("duration_s" in s for s in summary["steps"])
