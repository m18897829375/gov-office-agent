# -*- coding: utf-8 -*-
"""Probe deepeval 4.3.6 APIs available in the evalbench venv."""
import inspect
import sys

sys.stdout.reconfigure(encoding="utf-8")

from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric, GEval

for M in (FaithfulnessMetric, AnswerRelevancyMetric):
    print("=" * 30, M.__name__)
    print("init:", inspect.signature(M.__init__))
    src = inspect.getsource(M)
    print("src_len", len(src), "| mentions embed:", "embed" in src.lower())
    for ln in src.splitlines():
        if "embed" in ln.lower():
            print("   EMB:", ln.strip()[:150])

print("=" * 30, "GEval")
print("init:", inspect.signature(GEval.__init__))

print("=" * 30, "prompt templates")
import deepeval.metrics.faithfulness.template as ft

print("faithfulness template names:", [n for n in dir(ft) if not n.startswith("_")])
import deepeval.metrics.answer_relevancy.template as at

print("answer_relevancy template names:", [n for n in dir(at) if not n.startswith("_")])

print("=" * 30, "judge / engine")
import deepeval.metrics.g_eval.utils as gu

print("g_eval utils:", [n for n in dir(gu) if not n.startswith("_")][:30])

print("=" * 30, "evaluate api")
import deepeval

print([n for n in dir(deepeval) if not n.startswith("_")])
