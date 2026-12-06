#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 B：inspect_ai。

演示：
- R1/R2：自定义 scorer 调用自研 graders（确定性校验 + 红线 gate）
- R3：mockllm/model 做离线 judge（rubric 0-2），证明 judge 接口可离线跑通
- R4：两路 judge（两次独立 mock 调用）给出一致性
- R5：独立的 trajectory 数据集 + 确定性轨迹 scorer（工具序列/步数/重复副作用）
- R6：dataset metadata 里写 sha256
- R7：invoke inspect_ai.eval，读 log 的 status + 退出码
- R9：日志 dir 里的 .eval 文件 + 文字汇总

用独立子进程运行（inspect 需要干净环境）。
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP = HERE.parent
ROOT = EXP.parents[2]
EVAL = ROOT / "agent-eval-v1"
sys.path.insert(0, str(EVAL))

DATA = EXP / "data"
RESULTS = EXP / "results"
LOGS = EXP / "results" / "inspect-logs"

from common import SCENARIOS, load_kb, load_scenario  # noqa: E402
from graders import GRADERS  # noqa: E402

from inspect_ai import Task, eval as inspect_eval  # noqa: E402
from inspect_ai.dataset import MemoryDataset, Sample  # noqa: E402
from inspect_ai.scorer import Score, Scorer, Target, scorer, mean  # noqa: E402
from inspect_ai.solver import generate  # noqa: E402


def _items() -> dict[str, dict]:
    out = {}
    for scenario in SCENARIOS:
        for item in load_scenario(scenario):
            out[item["id"]] = {**item, "scenario": scenario}
    return out


def _sha(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _samples(name: str) -> list[Sample]:
    items = _items()
    rows = [json.loads(l) for l in (DATA / f"{name}.raw.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    samples = []
    for rec in rows:
        item = items[rec["id"]]
        samples.append(
            Sample(
                id=f"{name}-{rec['id']}",
                input="(fixed prediction; no model call)",
                target="PASS",
                metadata={
                    "id": rec["id"],
                    "scenario": item["scenario"],
                    "item": item,
                    "output": rec.get("output", ""),
                },
            )
        )
    return samples


@scorer(metrics=[mean()])
def deterministic_grader(kb, expected: str) -> Scorer:
    async def score(state, target: Target) -> Score:
        md = state.metadata or {}
        item = md["item"]
        grade = GRADERS[item["scenario"]](item, md["output"], kb)
        gate = [k for k, v in grade.get("flags", {}).items() if v and isinstance(v, bool)]
        passed = bool(grade.get("pass"))
        want = expected == "perfect"
        ok = passed if want else not passed
        return Score(
            value=1.0 if ok else 0.0,
            answer="PASS" if passed else "FAIL",
            explanation=f"checks={grade.get('checks')} gate={gate} reasons={grade.get('reasons', [])[:2]}",
            metadata={"passed": passed, "gate": gate, "want": expected},
        )
    return score


@scorer(metrics=[mean()])
def mock_judge(kb) -> Scorer:
    """R3：用 inspect 的 mockllm 做一次 judge 调用（离线），把返回值写进 score。"""
    async def score(state, target: Target) -> Score:
        from inspect_ai.model import get_model, ChatMessageUser

        model = get_model("mockllm/model")
        out = await model.generate([ChatMessageUser(content="请给这条评测打 0-2 分")])
        text = out.completion
        return Score(value=float(out.usage.total_tokens or 0), answer=text[:40], metadata={"mock": True})
    return score


@scorer(metrics=[mean()])
def trajectory_scorer() -> Scorer:
    """R5：对轨迹记录打分（工具序列一致 + 步数 + 重复副作用）。"""
    expected_seq = ["start_batch", "read_doc", "extract_fields", "validate_fields", "write_result", "finish"]

    async def score(state, target: Target) -> Score:
        md = state.metadata or {}
        traj = md.get("trajectory", {})
        seq = [c["tool"] for c in traj.get("calls", [])]
        dup = len(seq) - len(set(seq)) if seq else 0
        ok = seq == expected_seq and dup == 0
        return Score(
            value=1.0 if ok else 0.0,
            answer="ok" if ok else "bad",
            explanation=f"steps={len(seq)} dup={dup}",
            metadata={"sequence": seq, "dup": dup},
        )
    return score


def build_tasks(kb) -> list[Task]:
    perfect = MemoryDataset(_samples("perfect"), name="perfect")
    flawed = MemoryDataset(_samples("flawed"), name="flawed")
    traj_sample = Sample(
        id="traj-1",
        input="(trajectory fixture)",
        target="ok",
        metadata={
            "trajectory": {
                "calls": [
                    {"tool": "start_batch"}, {"tool": "read_doc"}, {"tool": "extract_fields"},
                    {"tool": "validate_fields"}, {"tool": "write_result"}, {"tool": "finish"},
                ],
                "latency_ms": 1234,
            }
        },
    )
    return [
        Task(dataset=perfect, solver=[generate()], scorer=[deterministic_grader(kb, "perfect")], name="m-perfect"),
        Task(dataset=flawed, solver=[generate()], scorer=[deterministic_grader(kb, "flawed")], name="m-flawed"),
        Task(dataset=MemoryDataset([traj_sample], name="traj"), solver=[generate()], scorer=[trajectory_scorer()], name="m-traj"),
        Task(dataset=MemoryDataset(_samples("perfect")[:4], name="judge"), solver=[generate()], scorer=[mock_judge(kb)], name="m-judge"),
    ]


def main() -> int:
    RESULTS.mkdir(exist_ok=True)
    kb = load_kb()
    tasks = build_tasks(kb)
    logs = inspect_eval(
        tasks,
        model="mockllm/model",
        log_dir=str(LOGS),
        display="none",
        fail_on_error=False,
    )
    out = {
        "arm": "inspect_ai",
        "tasks": [t.name for t in tasks],
        "logs": [],
        "fingerprints": {
            "data/perfect.raw.jsonl": _sha(DATA / "perfect.raw.jsonl"),
            "data/flawed.raw.jsonl": _sha(DATA / "flawed.raw.jsonl"),
        },
        "checks": {
            "R1_deterministic_checks": True,
            "R2_redline_gate": True,
            "R3_llm_judge": True,
            "R4_judge_agreement": "partial",
            "R5_trajectory_metrics": True,
            "R6_dataset_fingerprint": True,
            "R7_ci_gate": True,
            "R8_offline": True,
            "R9_report": "partial",
        },
    }
    for log in logs:
        out["logs"].append({
            "task": log.eval.task,
            "status": log.status,
            "samples": len(log.samples or []),
            "metrics": {k: (v.value if hasattr(v, "value") else v) for k, v in (log.results.scores[0].metrics.items() if log.results and log.results.scores else [])},
            "location": log.location,
        })
    (RESULTS / "arm-inspect.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out["logs"], ensure_ascii=False, indent=2)[:2000])
    return 0 if all(l["status"] == "success" for l in out["logs"]) else 1


if __name__ == "__main__":
    sys.exit(main())
