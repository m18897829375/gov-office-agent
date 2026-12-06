# -*- coding: utf-8 -*-
"""Probe ragas 0.4.4 collection metrics + llm_factory against DeepSeek + fastembed."""
import asyncio
import inspect
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")

import ragas.metrics.collections as C

print("collections:", [n for n in dir(C) if not n.startswith("_")])

from ragas.metrics.collections import (
    AnswerRelevancy,
    ContextPrecisionWithReference,
    Faithfulness,
)

for M in (Faithfulness, AnswerRelevancy, ContextPrecisionWithReference):
    print("=" * 20, M.__name__)
    print("init:", inspect.signature(M.__init__))
    print("ascore:", inspect.signature(M.ascore))
    try:
        print("single_turn_ascore:", inspect.signature(M.single_turn_ascore))
    except Exception as e:  # noqa: BLE001
        print("no single_turn_ascore", e)

import ragas.embeddings.base as eb

print("=" * 20, "BaseRagasEmbeddings")
be = eb.BaseRagasEmbeddings
print("abstract:", getattr(be, "__abstractmethods__", None))
print([m for m in dir(be) if "embed" in m])

print("=" * 20, "llm_factory deepseek smoke")
from openai import OpenAI

from ragas.llms import llm_factory

client = OpenAI(
    base_url="https://api.deepseek.com",
    api_key=os.environ["DEEPSEEK_API_KEY"],
    max_retries=2,
    timeout=120.0,
)
llm = llm_factory("deepseek-chat", client=client, temperature=0.0, max_tokens=4096)
print("llm:", type(llm).__name__, "| is_async:", getattr(llm, "is_async", None))
print("run_config?", hasattr(llm, "set_run_config"))

from pydantic import BaseModel


class Q(BaseModel):
    question: str


try:
    out = asyncio.run(llm.agenerate("请把这句话改写成一个问题，输出 JSON：{\"question\": ...}。句子：电梯维修资金可以使用。", Q))
    print("agenerate OK:", out)
except Exception as e:  # noqa: BLE001
    print("agenerate FAILED:", repr(e))
