"""共享夹具：临时运行时、确定性时钟、ID 生成器。"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
ROOT = Path(__file__).resolve().parents[1]
for _p in (SRC, ROOT):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from gov_harness.cli import build_runtime, make_ctx, make_subject  # noqa: E402
from gov_harness.models import (  # noqa: E402
    ApprovalStatus,
    Autonomy,
    Clearance,
    FakeClock,
    SeqIdGen,
    Subject,
)


@pytest.fixture()
def clock() -> FakeClock:
    return FakeClock(datetime(2026, 11, 23, 21, 0, 0))


@pytest.fixture()
def rt(tmp_path: Path, clock: FakeClock):
    runtime = build_runtime(tmp_path / "rt", clock=clock, ids=SeqIdGen())
    yield runtime
    runtime.close()


@pytest.fixture()
def task(rt) -> str:
    task_id = rt.ids.new("task")
    rt.store.create_task(task_id, "default", "clerk-01")
    return task_id


def ctx_for(
    rt,
    task_id: str,
    *,
    step: int = 1,
    role: str = "reviewer",
    clearance: Clearance | str = Clearance.INTERNAL,
    autonomy: Autonomy | None = None,
    approver=None,
):
    return make_ctx(
        rt,
        task_id,
        step=step,
        role=role,
        clearance=clearance,
        autonomy=autonomy,
        approver=approver,
    )


def approve(approver: str = "reviewer-02"):
    from gov_harness.gateway import ApprovalOutcome, ApprovalRequest

    def _provider(request: ApprovalRequest) -> ApprovalOutcome:
        return ApprovalOutcome(ApprovalStatus.APPROVED, approver=approver, reason="ok")

    return _provider


def reject(approver: str = "reviewer-02"):
    from gov_harness.gateway import ApprovalOutcome, ApprovalRequest

    def _provider(request: ApprovalRequest) -> ApprovalOutcome:
        return ApprovalOutcome(ApprovalStatus.REJECTED, approver=approver, reason="no")

    return _provider


__all__ = ["approve", "ctx_for", "make_subject", "reject", "Subject", "Clearance"]
