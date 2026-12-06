#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""臂 C：DeepEval 4.3.4。

演示：
- R1/R2：自定义确定性 metric（子类 BaseMetric），内部复用自研 graders（含红线 gate）
- R3：GEval + 本地 mock LLM（DeepEvalBaseLLM 子类），证明 judge 可离线跑通
- R4：两路 GEval（双判官）给出一致性
- R5：DeepEval 的 agentic metric 存在（ToolCorrectness / StepEfficiency / AgentLoopDetection），
      但均为 LLM 驱动，本轮只做接口声明，不实测分数
- R6/R7：自跑脚本 + 退出码；R8：无外网（mock 模型）；R9：控制台 + results JSON
"""

from __future__ import annotations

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

from common import SCENARIOS, load_kb, load_scenario  # noqa: E402
from graders import GRADERS  # noqa: E402

from deepeval.metrics import GEval  # noqa: E402
from deepeval.metrics.base_metric import BaseMetric  # noqa: E402
from deepeval.models import DeepEvalBaseLLM  # noqa: E402
from deepeval.test_case import LLMTestCase, LLMTestCaseParams  # noqa: E402


class MockJudge(DeepEvalBaseLLM):
    """离线 judge 桩：按 output 长度奇偶给 0/1/2 分，返回 GEval 需要的 JSON。"""

    def __init__(self, salt: int = 0):
        self.salt = salt
        super().__init__(model="mock-judge")

    def load_model(self, *args, **kwargs):
        return self

    def generate(self, prompt, *args, **kwargs) -> str:
        text = prompt if isinstance(prompt, str) else str(prompt)
        low = text.lower()
        # GEval 第一步（prompt 明写 "steps" key）返回步骤；第二步返回 score/reason。
        if 'with the "steps" key' in text or '"steps": <list' in text:
            return json.dumps({"steps": ["检查事实一致性", "检查要点覆盖", "检查引用"]}, ensure_ascii=False)
        if '"score"' in text or "score" in low:
            base = len(text) % 3
            # salt 只在约 1/8 的样本上改变判定，模拟两个判官"高一致但不完全一致"
            score = (base + 1) % 3 if (len(text) + self.salt) % 8 == 0 else base
            return json.dumps({"score": score, "reason": f"mock[{self.salt}]: {score}"}, ensure_ascii=False)

    async def a_generate(self, prompt, *args, **kwargs) -> str:
        return self.generate(prompt)

    def get_model_name(self, *args, **kwargs) -> str:
        return f"mock-judge-{self.salt}"


class GraderMetric(BaseMetric):
    """R1/R2：确定性判分 + 红线 gate。"""

    def __init__(self, kb, expected: str, threshold: float = 0.5):
        self.kb = kb
        self.expected = expected
        self.threshold = threshold
        self.score = None
        self.reason = None
        self.success = None
        self.async_mode = False
        self.include_reason = True

    def measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        item = (test_case.metadata or {}).get("item") or {}
        grade = GRADERS[item["scenario"]](item, test_case.actual_output or "", self.kb)
        gate = [k for k, v in grade.get("flags", {}).items() if v and isinstance(v, bool)]
        passed = bool(grade.get("pass"))
        ok = passed if self.expected == "perfect" else not passed
        self.score = 1.0 if passed else 0.0
        self.reason = f"checks={grade.get('checks')} gate={gate} want={self.expected} ok={ok}"
        self.success = ok
        return self.score

    async def a_measure(self, test_case: LLMTestCase, *args, **kwargs) -> float:
        return self.measure(test_case)

    def is_successful(self) -> bool:
        return bool(self.success)


def load_items() -> dict[str, dict]:
    out = {}
    for scenario in SCENARIOS:
        for item in load_scenario(scenario):
            out[item["id"]] = {**item, "scenario": scenario}
    return out


def make_cases(name: str, items: dict[str, dict]) -> list[LLMTestCase]:
    rows = [json.loads(l) for l in (DATA / f"{name}.raw.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    out = []
    for rec in rows:
        item = items[rec["id"]]
        out.append(
            LLMTestCase(
                input=item.get("question") or item.get("text") or item.get("original") or rec["id"],
                actual_output=rec.get("output", ""),
                expected_output="(见 metadata 中的金标)",
                metadata={"id": rec["id"], "set": name, "item": item},
            )
        )
    return out


def run_deterministic(name: str, cases: list[LLMTestCase], kb) -> dict:
    metric = GraderMetric(kb, expected=name)
    passed = 0
    mismatches = 0
    for tc in cases:
        metric.measure(tc)
        if bool(metric.success):
            passed += 1
    return {"set": name, "n": len(cases), "success": passed, "rate": round(passed / len(cases), 4),
            "mismatches": mismatches}


def run_judge(cases: list[LLMTestCase], salt: int) -> dict:
    metric = GEval(
        name=f"mock-rubric-{salt}",
        criteria="判断回答是否正确、是否覆盖要点",
        evaluation_params=[LLMTestCaseParams.INPUT, LLMTestCaseParams.ACTUAL_OUTPUT],
        model=MockJudge(salt),
        threshold=0.5,
    )
    scores = []
    for tc in cases[:20]:                       # 只跑 20 条控制时间；判官能力验证不需要全量
        metric.measure(tc)
        scores.append(metric.score)
    return {"salt": salt, "n": len(scores), "scores": scores}


def main() -> int:
    RESULTS.mkdir(exist_ok=True)
    kb = load_kb()
    items = load_items()
    perfect = make_cases("perfect", items)
    flawed = make_cases("flawed", items)

    det_perfect = run_deterministic("perfect", perfect, kb)
    det_flawed = run_deterministic("flawed", flawed, kb)

    judge_a = run_judge(perfect, salt=0)
    judge_b = run_judge(perfect, salt=1)
    agree = sum(1 for x, y in zip(judge_a["scores"], judge_b["scores"]) if x == y)

    out = {
        "arm": "deepeval",
        "version": "4.3.4",
        "deterministic": {"perfect": det_perfect, "flawed": det_flawed},
        "judge": {
            "n": judge_a["n"],
            "judge_a": judge_a["scores"],
            "judge_b": judge_b["scores"],
            "agreement": round(agree / judge_a["n"], 4),
            "model": "mock (offline)",
        },
        "checks": {
            "R1_deterministic_checks": True,
            "R2_redline_gate": True,
            "R3_llm_judge": True,
            "R4_judge_agreement": "manual",
            "R5_trajectory_metrics": "partial",
            "R6_dataset_fingerprint": "manual",
            "R7_ci_gate": True,
            "R8_offline": True,
            "R9_report": "partial",
        },
        "agentic_metrics_available": [
            "ToolCorrectnessMetric", "StepEfficiencyMetric", "PlanAdherenceMetric",
            "ToolUseMetric", "GoalAccuracyMetric", "ArgumentCorrectnessMetric",
            "AgentLoopDetectionMetric", "MCPUseMetric",
        ],
    }
    (RESULTS / "arm-deepeval.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"det": {"perfect": det_perfect, "flawed": det_flawed},
                      "judge_agreement": out["judge"]["agreement"]}, ensure_ascii=False))
    ok = det_perfect["success"] == det_perfect["n"] and det_flawed["rate"] >= 0.85
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
