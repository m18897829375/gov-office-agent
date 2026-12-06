# -*- coding: utf-8 -*-
"""Probe ragas 0.4.4 APIs available in the evalbench venv."""
import inspect
import sys

sys.stdout.reconfigure(encoding="utf-8")

from ragas.metrics import AnswerRelevancy, Faithfulness, LLMContextPrecisionWithReference

for M in (Faithfulness, AnswerRelevancy, LLMContextPrecisionWithReference):
    print("=" * 30, M.__name__)
    print("init:", inspect.signature(M.__init__))
    try:
        src = inspect.getsource(M)
        print("src_len", len(src), "| has_embed:", "embed" in src.lower())
    except Exception as e:
        print("src_err", e)

print("=" * 30, "ragas.llms")
import ragas.llms as R

print([n for n in dir(R) if not n.startswith("_")])

print("=" * 30, "llm_factory sig")
try:
    from ragas.llms import llm_factory

    print(inspect.signature(llm_factory))
except Exception as e:
    print("err", e)

print("=" * 30, "embeddings")
import ragas.embeddings as E

print([n for n in dir(E) if not n.startswith("_")])
try:
    from ragas.embeddings import embedding_factory

    print("embedding_factory:", inspect.signature(embedding_factory))
except Exception as e:
    print("err", e)
try:
    from ragas.embeddings.base import BaseEmbeddings

    print("BaseEmbeddings abstract:", BaseEmbeddings.__abstractmethods__)
except Exception as e:
    print("err", e)

print("=" * 30, "evaluate / dataset")
import ragas

print([n for n in dir(ragas) if not n.startswith("_")])
try:
    from ragas import EvaluationDataset, SingleTurnSample

    print("SingleTurnSample fields:", getattr(SingleTurnSample, "__fields__", None))
    print("SingleTurnSample init:", inspect.signature(SingleTurnSample.__init__))
except Exception as e:
    print("err", e)
try:
    print("evaluate:", inspect.signature(ragas.evaluate))
except Exception as e:
    print("err", e)

print("=" * 30, "prompts Chinese?")
try:
    from ragas.metrics.collections import faithfulness as fmod

    print("faithfulness module prompts:", [n for n in dir(fmod) if "prompt" in n.lower()])
except Exception as e:
    print("err", e)
