"""M4 门禁测试：结果级判定、轨迹指标、回归套件、fail-closed。

设计要点：
- 不重跑判分逻辑，直接复用 `agent-eval-v1` 的两套固定预测集（标准答案 / 劣质答案）；
- 门禁的"正确性"用**退出码 + report.json** 双重断言，避免只看 print；
- 轨迹指标用构造记录，覆盖 retry/duplicate/invalid 三类口径。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HARNESS = Path(__file__).resolve().parents[1]
EVAL = HARNESS / "eval"
if str(EVAL) not in sys.path:
    sys.path.insert(0, str(EVAL))

import gate  # noqa: E402
import trajectory_metrics as tm  # noqa: E402

# 数据集根目录与 gate 走**同一套三级回退**（`AGENT_EVAL_ROOT` → 同级 `agent-eval-v1`
# → `HARNESS/deploy/bundle/tree/agent-eval-v1`），因此不需要在仓库外新建同级目录，
# 也不再硬编码 `REPO / "agent-eval-v1"`。
# 回退链全不可用时，下面的 skipif 仍按原口径 skip（fail-closed，绝不误跑）。
AGENT_EVAL_ROOT = gate.resolve_agent_eval_root()
PERFECT = AGENT_EVAL_ROOT / "runs" / "20261123-203109-mock_perfect-verify" / "raw.jsonl"
FLAWED = AGENT_EVAL_ROOT / "runs" / "20261123-203032-mock_flawed-baseline" / "raw.jsonl"

pytestmark = pytest.mark.skipif(
    not (PERFECT.is_file() and FLAWED.is_file()),
    reason="agent-eval-v1 固定预测集缺失（只读依赖）",
)


def _payload(*extra: str):
    args = gate.build_parser().parse_args([*extra])
    return gate.run(args)


def _record(**over):
    base = {
        "task_id": "t1",
        "session_id": "s1",
        "step": 1,
        "tool": "lab.read_doc",
        "protocol": "builtin",
        "args_digest": "sha256:a",
        "result_digest": None,
        "verdict": "allow",
        "approval_id": None,
        "latency_ms": 1,
        "tokens": 0,
        "dedup_hit": False,
        "error_kind": None,
        "model_id": "moe-a3b",
        "prompt_fingerprint": "sha256:p",
        "policy_fingerprint": "sha256:q",
    }
    base.update(over)
    return base


def _write(tmp_path: Path, name: str, rows: list[dict]) -> Path:
    path = tmp_path / name
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def perfect_payload():
    return _payload("--predictions", str(PERFECT), "--suite", "full")


@pytest.fixture(scope="module")
def flawed_payload():
    return _payload("--predictions", str(FLAWED), "--suite", "full")


# --------------------------------------------------------------- 结果级门禁


def test_perfect_predictions_pass(perfect_payload):
    assert perfect_payload["gate"]["verdict"] == "PASS"
    assert perfect_payload["gate"]["exit_code"] == 0
    totals = perfect_payload["results"]["summary"]["totals"]
    assert totals == {"n": 110, "passed": 110, "pass_rate": 1.0}
    assert perfect_payload["results"]["red_lines"] == []
    assert perfect_payload["results"]["format_stats"]["pass_rate"] == 1.0


def test_flawed_predictions_fail_with_red_line_first(flawed_payload):
    assert flawed_payload["gate"]["verdict"] == "FAIL"
    assert flawed_payload["gate"]["exit_code"] == 1
    assert "红线" in flawed_payload["gate"]["top_reason"], "红线必须优先于通过率给出原因"
    assert flawed_payload["results"]["red_lines"], "劣质答案必须命中红线"
    assert flawed_payload["results"]["summary"]["totals"]["passed"] < 110


def test_cli_exit_codes_and_report_files(tmp_path):
    out = tmp_path / "out"
    assert gate.main(["--predictions", str(FLAWED), "--out", str(out), "--quiet"]) == 1
    md = (out / "report.md").read_text(encoding="utf-8").splitlines()
    assert md[0].startswith("# 门禁结论：FAIL")
    payload = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert payload["thresholds"]["sha256"].startswith("sha256:")
    assert payload["policy"]["fingerprint"]


def test_unknown_prediction_fails(tmp_path):
    pred = tmp_path / "pred.jsonl"
    pred.write_text(
        json.dumps({"id": "not-in-dataset", "scenario": "policy_qa", "output": "x"}) + "\n",
        encoding="utf-8",
    )
    payload = _payload("--predictions", str(pred), "--suite", "full")
    assert payload["gate"]["verdict"] == "FAIL"
    assert any("不认识的 id" in reason for reason in payload["gate"]["reasons"])


def test_thresholds_missing_failclosed(tmp_path):
    code = gate.main(
        [
            "--predictions",
            str(PERFECT),
            "--thresholds",
            str(tmp_path / "missing.yaml"),
            "--out",
            str(tmp_path / "out"),
            "--quiet",
        ]
    )
    assert code == 2, "阈值缺失必须 fail-closed（退出码 2）"


def test_pass_k_reports_trials_insufficient(perfect_payload):
    pk = perfect_payload["results"]["summary"]["per_scenario"]["policy_qa"]["pass_k"]
    assert pk["k"] == 3
    assert pk["eligible"] == 0, "单 trial 时不得声称 pass^k"


# ----------------------------------------------------------------- 轨迹指标


def test_trajectory_metrics_basic(tmp_path):
    rows = [
        _record(task_id="t1", step=1, tool="lab.read_doc", args_digest="sha256:a"),
        _record(task_id="t1", step=2, tool="lab.read_doc", args_digest="sha256:a"),  # retry
        _record(
            task_id="t2",
            step=1,
            tool="lab.write_record",
            args_digest="sha256:b",
            error_kind="timeout",
        ),
    ]
    metrics = tm.compute_from_path(
        _write(tmp_path, "traj.ndjson", rows), write_tools={"lab.write_record"}
    )
    assert metrics["records"] == 3
    assert metrics["tasks"] == 2
    assert metrics["invalid_records"] == 0
    assert metrics["steps_per_task"]["max"] == 2
    assert metrics["tool_error_rate"] == pytest.approx(1 / 3)
    assert metrics["retry_rate"] == pytest.approx(1 / 3)
    assert metrics["duplicate_side_effects"] == 0, "只读工具的重试不应计为重复副作用"
    assert metrics["duplicate_scope"] == "write_tools:1"
    assert metrics["tool_sequence_fingerprint"].startswith("sha256:")


def test_trajectory_invalid_record_counted_not_silently_dropped(tmp_path):
    broken = _record(task_id="t3")
    broken.pop("policy_fingerprint")
    path = _write(tmp_path, "bad.ndjson", [_record(), broken])
    metrics = tm.compute_from_path(path)
    assert metrics["records"] == 1
    assert metrics["invalid_records"] == 1
    assert metrics["invalid_samples"], "必须给出非法样本，不能静默"


def test_duplicate_side_effects_detected(tmp_path):
    rows = [
        _record(task_id="t1", tool="lab.write_record", args_digest="sha256:dup"),
        _record(task_id="t1", tool="lab.write_record", args_digest="sha256:dup"),
    ]
    metrics = tm.compute_from_path(_write(tmp_path, "dup.ndjson", rows))
    assert metrics["duplicate_side_effects"] == 1


def test_dedup_hit_is_not_duplicate(tmp_path):
    rows = [
        _record(task_id="t1", tool="lab.write_record", args_digest="sha256:dup"),
        _record(task_id="t1", tool="lab.write_record", args_digest="sha256:dup", dedup_hit=True),
    ]
    metrics = tm.compute_from_path(_write(tmp_path, "dedup.ndjson", rows))
    assert metrics["duplicate_side_effects"] == 0
    assert metrics["dedup_hits"] == 1


def test_denied_calls_never_count_as_duplicate(tmp_path):
    rows = [
        _record(task_id="t1", tool="lab.write_record", args_digest="sha256:deny", verdict="deny"),
        _record(task_id="t1", tool="lab.write_record", args_digest="sha256:deny", verdict="deny"),
    ]
    metrics = tm.compute_from_path(_write(tmp_path, "deny.ndjson", rows))
    assert metrics["duplicate_side_effects"] == 0


def test_default_duplicate_scope_is_conservative(tmp_path):
    """未声明 write_tools 时按 fail-closed 保守口径：所有工具都纳入重复统计。"""
    rows = [
        _record(task_id="t1", tool="lab.read_doc", args_digest="sha256:a"),
        _record(task_id="t1", tool="lab.read_doc", args_digest="sha256:a"),
    ]
    metrics = tm.compute_from_path(_write(tmp_path, "conservative.ndjson", rows))
    assert metrics["duplicate_side_effects"] == 1
    assert metrics["duplicate_scope"].startswith("all_tools")


def test_gate_hard_fails_on_trajectory_duplicate(tmp_path):
    rows = [
        _record(task_id="t1", tool="lab.write_record", args_digest="sha256:dup"),
        _record(task_id="t1", tool="lab.write_record", args_digest="sha256:dup"),
    ]
    path = _write(tmp_path, "dup.ndjson", rows)
    payload = _payload(
        "--predictions",
        str(PERFECT),
        "--trajectories",
        str(path),
        "--suite",
        "full",
    )
    assert payload["gate"]["verdict"] == "FAIL"
    assert any("duplicate_side_effects" in reason for reason in payload["gate"]["reasons"])


# ----------------------------------------------------------------- 永久回归


def test_regressions_suite_passes_and_meets_min_cases(tmp_path):
    payload = _payload("--suite", "regression")
    reg = payload["regressions"]
    assert reg["ok"] is True
    assert reg["failed"] == 0
    assert reg["total"] >= 10, "05 §5 要求至少 10 条永久回归用例"
    ids = {row["id"] for row in reg["results"]}
    assert {"REG-005", "REG-011", "REG-012", "REG-013"} <= ids, "关键缺陷必须各有一条"
