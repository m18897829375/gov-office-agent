# -*- coding: utf-8 -*-
"""Pilot: can DeepEval's metric prompts be switched to Chinese?

Subclasses the bundled template classes (FaithfulnessTemplate from
deepeval.metrics.faithfulness.faithfulness, AnswerRelevancyTemplate from
deepeval.metrics.answer_relevancy.answer_relevancy) and passes them as
`evaluation_template=`. Scores are compared with the default-English run.
"""
import asyncio
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")

from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric
from deepeval.metrics.answer_relevancy.answer_relevancy import AnswerRelevancyTemplate
from deepeval.metrics.faithfulness.faithfulness import FaithfulnessTemplate
from deepeval.models.llms.deepseek_model import DeepSeekModel
from deepeval.test_case import LLMTestCase

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = "/root/autodl-tmp/evalbench/data"

TRUTHS = """请阅读下面的【文本】，提取出其中可以直接推断出的、全面的事实性陈述。
要求：陈述必须连贯、不得脱离上下文断章取义；只要能被文本支持即可，不要求与客观事实一致。

文本：
{retrieval_context}

只输出 JSON，格式为：{{"truths": ["陈述1", "陈述2"]}}"""

CLAIMS = """请把下面的【回答】拆解为一条条独立的、可核查的事实性陈述（claim）。
要求：每条陈述只包含一个事实点；保留原文中的数字、单位、文号、时限等限定条件。

回答：
{actual_output}

只输出 JSON，格式为：{{"claims": ["陈述1", "陈述2"]}}"""

VERDICTS = """下面是【检索上下文】与从回答中抽取的若干条【陈述】。
请逐条判断每条陈述是否被检索上下文支持，verdict 只能取 "yes"（支持）、"no"（不支持/矛盾）、"borderline"（部分支持或含糊）。
仅当 verdict 为 "no" 或 "borderline" 时给出 reason，并在 reason 中引用上下文事实说明。

检索上下文：
{retrieval_context}

陈述：
{claims}

只输出 JSON，格式为：{{"verdicts": [{{"verdict": "yes"}}, {{"verdict": "no", "reason": "上下文未提及……"}}]}}"""

REASON = """根据忠实度得分 {score} 与下列矛盾点，用一句简洁的中文说明该得分的原因。
若没有矛盾点，请正面说明回答与上下文一致。
矛盾点：{contradictions}

只输出 JSON，格式为：{{"reason": "……"}}"""

AR_STATEMENTS = """请把下面的【回答】拆解为一条条独立陈述，用于判断回答是否切题。
含糊的表述、单个词也可以作为陈述，但必须是完整语义单元。

回答：
{text}

只输出 JSON，格式为：{{"statements": ["陈述1", "陈述2"]}}"""

AR_VERDICTS = """下面给出【用户问题】与从回答中拆解出的【陈述】。
请逐条判断该陈述是否切题地回应了用户问题：verdict 取 "yes"（切题）、"no"（不切题）、"borderline"（弱相关/补充信息）。
仅当 verdict 为 "no" 或 "borderline" 时给出 reason。

用户问题：
{input}

陈述：
{statements}

只输出 JSON，格式为：{{"verdicts": [{{"verdict": "yes"}}, {{"verdict": "no", "reason": "……"}}]}}"""

AR_REASON = """下面是一次回答相关性评分的结果。
用户问题：{input}
相关性得分：{answer_relevancy_score}
被判为不切题的陈述及原因：{irrelevant_statements}

请用一句中文说明该得分的原因（只解释得分，不要评价或复述回答内容本身）。

只输出 JSON，格式为：{{"reason": "……"}}"""


class ZhFaithfulness(FaithfulnessTemplate):
    @staticmethod
    def generate_truths(*args, **kwargs):
        return TRUTHS.replace("{retrieval_context}", str(kwargs.get("retrieval_context", "")))

    @staticmethod
    def generate_claims(*args, **kwargs):
        return CLAIMS.replace("{actual_output}", str(kwargs.get("actual_output", "")))

    @staticmethod
    def generate_verdicts(*args, **kwargs):
        s = VERDICTS.replace("{retrieval_context}", str(kwargs.get("retrieval_context", "")))
        return s.replace("{claims}", str(kwargs.get("claims", "")))

    @staticmethod
    def generate_reason(*args, **kwargs):
        s = REASON.replace("{score}", str(kwargs.get("score", "")))
        return s.replace("{contradictions}", str(kwargs.get("contradictions", "")))


class ZhAnswerRelevancy(AnswerRelevancyTemplate):
    @staticmethod
    def generate_statements(*args, **kwargs):
        return AR_STATEMENTS.replace("{text}", str(kwargs.get("text", "")))

    @staticmethod
    def generate_verdicts(*args, **kwargs):
        s = AR_VERDICTS.replace("{input}", str(kwargs.get("input", "")))
        return s.replace("{statements}", str(kwargs.get("statements", "")))

    @staticmethod
    def generate_reason(*args, **kwargs):
        s = AR_REASON.replace("{input}", str(kwargs.get("input", "")))
        s = s.replace("{answer_relevancy_score}", str(kwargs.get("answer_relevancy_score", "")))
        return s.replace("{irrelevant_statements}", str(kwargs.get("irrelevant_statements", "")))


PILOT_IDS = [
    ("s1-v1", "s1-real-0001"),
    ("s2-v1", "s2-real-0001"),
    ("agent-s3-v2", "s3-dc-0028"),
]


async def main():
    rows = json.load(open(os.path.join(HERE, "contexts.json"), encoding="utf-8"))
    index = {(r["run"], r["id"]): r for r in rows}
    judge = DeepSeekModel(model="deepseek-chat", temperature=0.0)
    out = []
    for run, rid in PILOT_IDS:
        row = index[(run, rid)]
        ctx = (row.get("materials_text") or "").strip() or (row.get("context_or_task") or "").strip()
        with open(os.path.join(DATA, run, rid + ".md"), encoding="utf-8") as fh:
            text = fh.read()
        tc = LLMTestCase(input=row["query"], actual_output=text, retrieval_context=[ctx])
        f = FaithfulnessMetric(model=judge, evaluation_template=ZhFaithfulness)
        r = AnswerRelevancyMetric(model=judge, evaluation_template=ZhAnswerRelevancy)
        rec = {"run": run, "id": rid}
        try:
            rec["faithfulness_zh"] = float(await f.a_measure(tc, _show_indicator=False))
            rec["faithfulness_reason_zh"] = f.reason
            rec["faithfulness_err"] = f.error
        except Exception as e:  # noqa: BLE001
            rec["faithfulness_err"] = repr(e)[:300]
        try:
            rec["relevancy_zh"] = float(await r.a_measure(tc, _show_indicator=False))
            rec["relevancy_reason_zh"] = r.reason
            rec["relevancy_err"] = r.error
        except Exception as e:  # noqa: BLE001
            rec["relevancy_err"] = repr(e)[:300]
        print(json.dumps(rec, ensure_ascii=False)[:900], flush=True)
        out.append(rec)
    with open(os.path.join(HERE, "pilot_zh.json"), "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    print("wrote pilot_zh.json")


if __name__ == "__main__":
    asyncio.run(main())
