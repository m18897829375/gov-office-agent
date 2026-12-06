"""数据飞轮测试：幂等、候选筛选、提升、回归关联、状态。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
if str(HARNESS_ROOT) not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT))

from training.flywheel import Flywheel, FlywheelError  # noqa: E402


def test_submit_feedback_idempotent(tmp_path: Path) -> None:
    fw = Flywheel(tmp_path / "fw")
    a = fw.submit_feedback(task_id="t1", label=0.8, note="good")
    b = fw.submit_feedback(task_id="t1", label=0.8, note="good")
    assert a["created"] is True
    assert b["created"] is False
    assert a["id"] == b["id"]
    assert fw.state()["feedback"] == 1


def test_submit_feedback_validation(tmp_path: Path) -> None:
    fw = Flywheel(tmp_path / "fw")
    with pytest.raises(FlywheelError):
        fw.submit_feedback(task_id="", label=0.1)
    with pytest.raises(FlywheelError):
        fw.submit_feedback(task_id="t1", label=2.0)
    with pytest.raises(FlywheelError):
        fw.submit_feedback(task_id="t1", label="not-a-number")


def test_list_candidates_filter_and_promoted(tmp_path: Path) -> None:
    fw = Flywheel(tmp_path / "fw")
    low = fw.submit_feedback(task_id="t-low", label=0.1, note="meh")["id"]
    high = fw.submit_feedback(task_id="t-high", label=0.9, note="great")["id"]
    candidates = fw.list_candidates(min_label=0.5)
    assert [c["candidate_id"] for c in candidates] == [high]
    fw.promote(high)
    assert fw.list_candidates(min_label=0.5) == []
    assert [c["candidate_id"] for c in fw.list_candidates(min_label=0.5, include_promoted=True)] == [high]
    # 默认 min_label=0.0：低分候选仍在候选池（只有 promoted 会被排除）
    assert low in [c["candidate_id"] for c in fw.list_candidates()]


def test_promote_unknown_raises(tmp_path: Path) -> None:
    fw = Flywheel(tmp_path / "fw")
    with pytest.raises(FlywheelError):
        fw.promote("nope")


def test_promote_writes_pending_and_idempotent(tmp_path: Path) -> None:
    fw = Flywheel(tmp_path / "fw")
    cid = fw.submit_feedback(task_id="t1", label=0.9, note="ok")["id"]
    first = fw.promote(cid)
    second = fw.promote(cid)
    assert first["created"] is True and second["created"] is False
    pending = Path(first["path"])
    assert pending.is_file()
    entry = json.loads(pending.read_text(encoding="utf-8"))
    assert entry["review_required"] is True
    assert entry["task_id"] == "t1"
    # 关键：不得直接写 eval/regressions
    assert "eval/regressions" not in str(pending).replace("\\", "/")


def test_link_regression_idempotent_and_pending(tmp_path: Path) -> None:
    fw = Flywheel(tmp_path / "fw")
    cid = fw.submit_feedback(task_id="t1", label=0.9, note="ok")["id"]
    a = fw.link_regression(candidate_id=cid, regression_id="REG-001")
    b = fw.link_regression(candidate_id=cid, regression_id="REG-001")
    assert a["created"] is True and b["created"] is False
    pending = Path(a["pending_file"])
    assert pending.is_file()
    items = json.loads(pending.read_text(encoding="utf-8"))
    assert items[0]["regression_id"] == "REG-001"
    assert fw.state()["links"] == 1


def test_link_requires_both_ids(tmp_path: Path) -> None:
    fw = Flywheel(tmp_path / "fw")
    with pytest.raises(FlywheelError):
        fw.link_regression(candidate_id="", regression_id="REG-1")
