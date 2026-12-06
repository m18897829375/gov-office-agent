#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""judge 校准管线单测（T19）。

底线要求（本文件就是在守它）：
- **没有人工标签时只能 pending，绝不输出"通过"**；
- 只有显式 `--allow-synthetic-for-test` 才会合成 κ，且必须标 `synthetic=true`；
- κ 低于 0.7 → 退出码 1。
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "eval"
if str(EVAL) not in sys.path:
    sys.path.insert(0, str(EVAL))

import calibrate  # noqa: E402
import judge as judge_mod  # noqa: E402


def _write_labels(tmp_path: Path, rows: list[dict[str, str]]) -> Path:
    path = tmp_path / "labels.csv"
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(judge_mod.LABEL_COLUMNS))
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def _row(case_id: str, judge1: str, judge2: str, human: str = "") -> dict[str, str]:
    return {"case_id": case_id, "rubric": "policy_qa", "judge1": judge1, "judge2": judge2, "human": human}


# ------------------------------------------------------------------ κ


def test_kappa_known_value() -> None:
    # a=[1,1,0,0], b=[1,0,0,0]：po=0.75，pe=0.5 → κ=0.5
    assert judge_mod.cohen_kappa([1, 1, 0, 0], [1, 0, 0, 0]) == pytest.approx(0.5)


def test_kappa_identical_and_degenerate() -> None:
    assert judge_mod.cohen_kappa([1, 0, 1], [1, 0, 1]) == pytest.approx(1.0)
    assert judge_mod.cohen_kappa([], []) is None
    assert judge_mod.cohen_kappa([1, 0], [1]) is None


def test_load_labels_rejects_missing_columns(tmp_path: Path) -> None:
    bad = tmp_path / "bad.csv"
    bad.write_text("case_id,rubric\na,b\n", encoding="utf-8")
    with pytest.raises(ValueError):
        judge_mod.load_labels(bad)


# ------------------------------------------------------ pending / synthetic


def test_calibrate_pending_when_no_human(tmp_path: Path) -> None:
    path = _write_labels(
        tmp_path, [_row(f"c{i}", "1", "1") for i in range(5)]
    )
    rows = judge_mod.load_labels(path)
    result = calibrate.calibrate(rows)
    assert result["status"] == "pending_human_labels"
    assert result["synthetic"] is False
    assert result["kappa"] == {}
    assert result["n_with_human"] == 0
    assert "不计算 κ" in result["message"]


def test_calibrate_synthetic_is_labelled(tmp_path: Path) -> None:
    path = _write_labels(tmp_path, [_row(f"c{i}", "1", "1") for i in range(5)])
    rows = judge_mod.load_labels(path)
    result = calibrate.calibrate(rows, allow_synthetic=True)
    assert result["status"] == "synthetic"
    assert result["synthetic"] is True
    assert result["kappa"]["human_vs_judge1"] == pytest.approx(1.0)
    assert "仅测试" in result["message"]


def test_calibrate_below_threshold_flagged() -> None:
    # judge1 与 human 完全反向 → κ 为负
    rows = [
        _row(f"c{i}", str(i % 2), str(i % 2), str((i + 1) % 2)) for i in range(20)
    ]
    result = calibrate.calibrate(rows, min_kappa=0.7)
    assert result["status"] == "below_threshold"
    assert result["kappa"]["human_vs_judge1"] is not None
    assert result["kappa"]["human_vs_judge1"] < 0.7
    assert result["message"].startswith("κ 未达")


def test_calibrate_passes_on_full_agreement() -> None:
    rows = [_row(f"c{i}", "1" if i < 10 else "0", "1" if i < 10 else "0", "1" if i < 10 else "0") for i in range(20)]
    result = calibrate.calibrate(rows, min_kappa=0.7)
    assert result["status"] == "calibrated"
    assert result["kappa"]["human_vs_judge1"] == pytest.approx(1.0)
    assert result["kappa"]["judge1_vs_judge2"] == pytest.approx(1.0)


# ---------------------------------------------------------------- CLI 退出码


def test_main_pending_exit_zero(tmp_path: Path) -> None:
    path = _write_labels(tmp_path, [_row(f"c{i}", "1", "1") for i in range(3)])
    rc = calibrate.main(["--labels", str(path), "--out", str(tmp_path / "out")])
    assert rc == 0
    payload = (tmp_path / "out" / "calibration.json").read_text(encoding="utf-8")
    assert "pending_human_labels" in payload


def test_main_below_threshold_exit_one(tmp_path: Path) -> None:
    rows = [_row(f"c{i}", str(i % 2), str(i % 2), str((i + 1) % 2)) for i in range(20)]
    path = _write_labels(tmp_path, rows)
    rc = calibrate.main(["--labels", str(path), "--out", str(tmp_path / "out")])
    assert rc == 1


def test_main_missing_labels_file_is_pending(tmp_path: Path) -> None:
    rc = calibrate.main(["--labels", str(tmp_path / "nope.csv"), "--out", str(tmp_path / "out")])
    assert rc == 0


def test_fingerprint_changes_with_rows(tmp_path: Path) -> None:
    rows_a = [_row("c1", "1", "1", "1")]
    rows_b = [_row("c1", "1", "1", "0")]
    assert judge_mod.fingerprint_rows(rows_a) != judge_mod.fingerprint_rows(rows_b)
