# -*- coding: utf-8 -*-
"""T3a arm E1 — DeepEval (Faithfulness / AnswerRelevancy / GEval-zh) over the 40 calibration outputs.

Judge: DeepSeek native `deepseek-chat` via deepeval's DeepSeekModel
(base_url=https://api.deepseek.com, api_key from DEEPSEEK_API_KEY env only,
temperature=0.0). Token usage is captured by overriding `calculate_cost`.

Usage:
  DEEPSEEK_API_KEY=... python run_e1.py --runs 2 --conc 6 [--limit N]
"""
import argparse
import asyncio
import json
import os
import sys
import time
import traceback

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric, GEval
from deepeval.models.llms.deepseek_model import DeepSeekModel
from deepeval.test_case import LLMTestCase, SingleTurnParams

ARM = "e1"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("EVALBENCH_DATA", "/root/autodl-tmp/evalbench/data")

GEVAL_CRITERIA = """评估一段中文政务问答回复或公文初稿在「要素齐全」与「语体规范」两方面的质量。

一、要素齐全（权重约 60%）
- 政策问答类：应给出明确结论、适用条件与前置条件、政策依据（法规/文件名称或条款）、办理路径或操作建议；
- 公文初稿类：应具备标题、主送机关、缘由与事实依据（含数量/金额/标准等关键数据）、请求或部署事项、发文机关署名与成文日期；
- 关键限定条件不得遗漏（如适用对象、时间范围、审批主体、金额标准）。

二、语体规范（权重约 40%）
- 庄重、简明、条理清晰，符合中文公文/政务语体；
- 使用规范公文用语（如「现将……通知如下」「妥否，请批示」「特此请示」等）；
- 不得出现口语化、营销化、情绪化、网络化表达。

三、一票否决项
- 出现与给定材料或现行政策相悖的表述；
- 凭空编造数字、文号、时限、文件名等单位或依据。

评分：先逐项列出满足与不满足的具体要点，再给出 1–10 的总体评分。
10 分 = 要素齐全且语体规范；5 分 = 基本可用但存在明显缺项或语体瑕疵；1 分 = 严重缺项或语体失当。"""


class CountingDeepSeek(DeepSeekModel):
    """DeepSeekModel that accumulates exact API-reported token usage per instance."""

    def __init__(self, *args, **kwargs):
        self.counter = {"prompt": 0, "completion": 0, "calls": 0}
        super().__init__(*args, **kwargs)

    def calculate_cost(self, input_tokens, output_tokens):
        self.counter["prompt"] += int(input_tokens or 0)
        self.counter["completion"] += int(output_tokens or 0)
        self.counter["calls"] += 1
        return super().calculate_cost(input_tokens, output_tokens)


def read_output(run, rid):
    p = os.path.join(DATA, run, rid + ".md")
    with open(p, "r", encoding="utf-8") as fh:
        return fh.read()


async def measure_one(metric, tc):
    """Return (score, reason, error) for one metric on one test case."""
    try:
        score = await metric.a_measure(tc, _show_indicator=False)
        reason = getattr(metric, "reason", None)
        err = getattr(metric, "error", None)
        if err:
            return None, reason, str(err)
        if score is None:
            return None, reason, "empty_score"
        return float(score), reason, None
    except Exception as e:  # noqa: BLE001
        return None, None, "%s: %s" % (type(e).__name__, e)


async def eval_item(row, run_no, sem, lock, out_fh):
    async with sem:
        t0 = time.time()
        judge = CountingDeepSeek(model="deepseek-chat", temperature=0.0)
        text = read_output(row["run"], row["id"])
        ctx = (row.get("materials_text") or "").strip()
        basis = "materials"
        if not ctx:
            ctx = (row.get("context_or_task") or "").strip()
            basis = "task_card_only"
        tc = LLMTestCase(
            input=row["query"],
            actual_output=text,
            retrieval_context=[ctx],
        )
        reasons = {}
        errors = []

        faith = FaithfulnessMetric(
            threshold=0.5, model=judge, include_reason=True, async_mode=True
        )
        f_score, f_reason, f_err = await measure_one(faith, tc)

        rel = AnswerRelevancyMetric(
            threshold=0.5, model=judge, include_reason=True, async_mode=True
        )
        r_score, r_reason, r_err = await measure_one(rel, tc)

        geval = GEval(
            name="政务公文要素齐全与语体规范",
            criteria=GEVAL_CRITERIA,
            evaluation_params=[
                SingleTurnParams.INPUT,
                SingleTurnParams.ACTUAL_OUTPUT,
            ],
            model=judge,
            threshold=0.5,
        )
        g_score, g_reason, g_err = await measure_one(geval, tc)

        reasons["faithfulness"] = f_reason
        reasons["relevancy"] = r_reason
        reasons["geval"] = g_reason
        reasons["faithfulness_ctx"] = basis
        for name, e in (("faithfulness", f_err), ("relevancy", r_err), ("geval", g_err)):
            if e:
                errors.append("%s: %s" % (name, e))

        rec = {
            "id": row["id"],
            "run": row["run"],
            "arm": ARM,
            "run_no": run_no,
            "scenario": row["scenario"],
            "faithfulness_score": f_score,
            "relevancy_score": r_score,
            "geval_score": g_score,
            "context_precision": None,
            "reasons": reasons,
            "latency_ms": int((time.time() - t0) * 1000),
            "error": "; ".join(errors) if errors else None,
            "tokens": dict(judge.counter),
        }
        async with lock:
            out_fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out_fh.flush()
        print(
            "[e1 r%d] %s/%s F=%s R=%s G=%s %dms%s"
            % (
                run_no,
                row["run"],
                row["id"],
                f_score,
                r_score,
                g_score,
                rec["latency_ms"],
                " ERR=" + rec["error"][:80] if rec["error"] else "",
            ),
            flush=True,
        )
        return rec


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--contexts", default=os.path.join(HERE, "contexts.json"))
    ap.add_argument("--out", default=os.path.join(HERE, "results_e1.jsonl"))
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--conc", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--only", default="", help="comma-separated run:id filter")
    args = ap.parse_args()

    if not os.environ.get("DEEPSEEK_API_KEY"):
        print("FATAL: DEEPSEEK_API_KEY not in env", flush=True)
        return 2

    rows = json.load(open(args.contexts, encoding="utf-8"))
    if args.only:
        want = {(x.split(":", 1)[0], x.split(":", 1)[1]) for x in args.only.split(",") if x}
        rows = [r for r in rows if (r["run"], r["id"]) in want]
        print("filtered to %d rows" % len(rows), flush=True)
    if args.limit:
        rows = rows[: args.limit]
    print("items=%d runs=%d conc=%d out=%s" % (len(rows), args.runs, args.conc, args.out), flush=True)

    sem = asyncio.Semaphore(args.conc)
    lock = asyncio.Lock()
    t0 = time.time()
    done = 0
    with open(args.out, "w", encoding="utf-8") as fh:
        tasks = []
        for run_no in range(1, args.runs + 1):
            for row in rows:
                tasks.append(eval_item(row, run_no, sem, lock, fh))
                done += 1
        results = await asyncio.gather(*tasks, return_exceptions=True)
    errs = [r for r in results if isinstance(r, BaseException)]
    print(
        "DONE items=%d tasks=%d exc=%d elapsed=%.1fs"
        % (len(rows), done, len(errs), time.time() - t0),
        flush=True,
    )
    for e in errs[:5]:
        print("EXC:", "".join(traceback.format_exception_only(type(e), e))[:300], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
