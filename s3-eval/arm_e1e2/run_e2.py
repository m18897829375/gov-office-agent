# -*- coding: utf-8 -*-
"""T3a arm E2 — RAGAS 0.4.4 (faithfulness / answer_relevancy + context_precision for S1).

Judge: `llm_factory("deepseek-chat", client=OpenAI(base_url=https://api.deepseek.com),
temperature=0.0)` (instructor structured output).
Embeddings (answer_relevancy only): fastembed BAAI/bge-small-zh-v1.5 on CPU — local,
deterministic, no extra API. Token usage is captured at the HTTP layer via an httpx
response hook attached to the per-item OpenAI client.

Usage:
  DEEPSEEK_API_KEY=... python run_e2.py --runs 2 --conc 6 [--limit N]
"""
import argparse
import asyncio
import json
import os
import sys
import threading
import time
import traceback

sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

import httpx
from openai import OpenAI

from ragas.embeddings.base import BaseRagasEmbedding
from ragas.llms import llm_factory
from ragas.metrics.collections import (
    AnswerRelevancy,
    ContextPrecisionWithReference,
    Faithfulness,
)

ARM = "e2"
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("EVALBENCH_DATA", "/root/autodl-tmp/evalbench/data")
EMB_MODEL = os.environ.get("E2_EMB_MODEL", "BAAI/bge-small-zh-v1.5")


class FastEmbedEmbedding(BaseRagasEmbedding):
    """ragas BaseRagasEmbedding backed by fastembed (ONNX, CPU)."""

    def __init__(self, model_name=EMB_MODEL, cache=None):
        super().__init__(cache=cache)
        from fastembed import TextEmbedding

        self._model_name = model_name
        self._model = TextEmbedding(model_name=model_name)
        self._lock = threading.Lock()

    def embed_text(self, text, **kwargs):
        with self._lock:
            vecs = list(self._model.embed([text]))
        return [float(x) for x in vecs[0]]

    async def aembed_text(self, text, **kwargs):
        return await asyncio.to_thread(self.embed_text, text)

    def embed_texts(self, texts, **kwargs):
        with self._lock:
            vecs = list(self._model.embed(list(texts)))
        return [[float(x) for x in v] for v in vecs]

    async def aembed_texts(self, texts, **kwargs):
        return await asyncio.to_thread(self.embed_texts, texts)


_EMB = None
_EMB_LOCK = threading.Lock()


def get_embedding():
    global _EMB
    with _EMB_LOCK:
        if _EMB is None:
            print("loading embedding model:", EMB_MODEL, flush=True)
            _EMB = FastEmbedEmbedding()
        return _EMB


class UsageCounter:
    """Counts API-reported tokens and keeps the raw judge I/O for reason extraction."""

    def __init__(self, keep_io=False):
        self.d = {"prompt": 0, "completion": 0, "calls": 0}
        self.lock = threading.Lock()
        self.keep_io = keep_io
        self.io = []

    def hook(self, response):
        try:
            if response.status_code != 200:
                return
            pool = response.read()
            payload = json.loads(pool)
            usage = payload.get("usage") or {}
            p = int(usage.get("prompt_tokens") or 0)
            c = int(usage.get("completion_tokens") or 0)
            with self.lock:
                self.d["prompt"] += p
                self.d["completion"] += c
                self.d["calls"] += 1
                if self.keep_io:
                    try:
                        req = json.loads(response.request.content or b"{}")
                    except Exception:  # noqa: BLE001
                        req = {}
                    msgs = req.get("messages") or []
                    self.io.append(
                        {
                            "prompt": msgs[0].get("content", "") if msgs else "",
                            "resp": payload,
                        }
                    )
        except Exception:  # noqa: BLE001
            pass


def build_llm(counter, max_tokens=8192):
    client = OpenAI(
        base_url="https://api.deepseek.com",
        api_key=os.environ["DEEPSEEK_API_KEY"],
        max_retries=3,
        timeout=180.0,
        http_client=httpx.Client(
            timeout=httpx.Timeout(180.0, connect=15.0),
            event_hooks={"response": [counter.hook]},
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=8),
        ),
    )
    return llm_factory(
        "deepseek-chat", client=client, temperature=0.0, max_tokens=max_tokens
    )


def read_output(run, rid):
    with open(os.path.join(DATA, run, rid + ".md"), "r", encoding="utf-8") as fh:
        return fh.read()


def _content(ev):
    try:
        return json.loads(ev["resp"]["choices"][0]["message"]["content"])
    except Exception:  # noqa: BLE001
        return None


def derive_reasons(io):
    """RAGAS 0.4 collection metrics return value only; rebuild a compact reason
    from the raw judge I/O captured at the HTTP layer."""
    faith = None
    rel_bits = []
    for ev in io:
        data = _content(ev)
        if not isinstance(data, dict):
            continue
        st = data.get("statements")
        if isinstance(st, list) and st and isinstance(st[0], dict) and "verdict" in st[0]:
            supp = [s for s in st if int(s.get("verdict", 0) or 0) == 1]
            bad = [s for s in st if int(s.get("verdict", 0) or 0) != 1]
            faith = "上下文支持的陈述 %d/%d" % (len(supp), len(st))
            if bad:
                ex = [str(b.get("reason") or b.get("statement"))[:120] for b in bad[:2]]
                faith += "；未支持示例：" + " | ".join(ex)
        if "question" in data and "noncommittal" in data:
            rel_bits.append(data)
    rel = None
    if rel_bits:
        nc = [b for b in rel_bits if int(b.get("noncommittal", 0) or 0) == 1]
        rel = "由回答反推问题 %d 个，noncommittal=%d" % (len(rel_bits), len(nc))
        qs = [str(b.get("question"))[:80] for b in rel_bits[:2]]
        rel += "；示例：" + " / ".join(qs)
    return faith, rel


async def score_metric(coro_factory):
    try:
        res = await coro_factory()
        val = getattr(res, "value", None)
        reason = getattr(res, "reason", None)
        if val is None:
            return None, reason, "empty_score"
        return float(val), reason, None
    except Exception as e:  # noqa: BLE001
        return None, None, "%s: %s" % (type(e).__name__, str(e)[:400])


async def eval_item(row, run_no, sem, lock, out_fh, dump_io=None, max_tokens=8192):
    async with sem:
        t0 = time.time()
        counter = UsageCounter(keep_io=True)
        llm = build_llm(counter, max_tokens=max_tokens)
        text = read_output(row["run"], row["id"])
        mats = (row.get("materials_text") or "").strip()
        basis = "materials"
        ctx = mats
        if not ctx:
            ctx = (row.get("context_or_task") or "").strip()
            basis = "task_card_only"
        reasons = {}
        errors = []

        faith = Faithfulness(llm=llm)
        f_score, f_reason, f_err = await score_metric(
            lambda: faith.ascore(
                user_input=row["query"], response=text, retrieved_contexts=[ctx]
            )
        )
        rel = AnswerRelevancy(llm=llm, embeddings=get_embedding(), strictness=3)
        r_score, r_reason, r_err = await score_metric(
            lambda: rel.ascore(user_input=row["query"], response=text)
        )

        cp_score = None
        if row["scenario"] == "s1":
            if mats:
                cp = ContextPrecisionWithReference(llm=llm)
                cp_score, cp_reason, cp_err = await score_metric(
                    lambda: cp.ascore(
                        user_input=row["query"],
                        reference=row["gold"],
                        retrieved_contexts=[mats],
                    )
                )
            else:
                cp_reason, cp_err = (
                    "S1 calibration item has no retrieved material/documents; "
                    "context_precision is not computable",
                    "no_candidate_context",
                )
            reasons["context_precision"] = cp_reason
        else:
            cp_err = None

        d_faith, d_rel = derive_reasons(counter.io)
        reasons["faithfulness"] = f_reason or d_faith
        reasons["relevancy"] = r_reason or d_rel
        reasons["faithfulness_ctx"] = basis
        if dump_io is not None:
            dump_io.append(
                {
                    "id": row["id"],
                    "run": row["run"],
                    "run_no": run_no,
                    "io": [
                        {
                            "prompt_head": ev["prompt"][:400],
                            "content": (
                                ev["resp"].get("choices", [{}])[0]
                                .get("message", {})
                                .get("content", "")[:1200]
                            ),
                        }
                        for ev in counter.io
                    ],
                }
            )
        for name, e in (
            ("faithfulness", f_err),
            ("relevancy", r_err),
            ("context_precision", cp_err),
        ):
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
            "geval_score": None,
            "context_precision": cp_score,
            "reasons": reasons,
            "latency_ms": int((time.time() - t0) * 1000),
            "error": "; ".join(errors) if errors else None,
            "tokens": dict(counter.d),
            "embedding_model": EMB_MODEL,
        }
        async with lock:
            out_fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            out_fh.flush()
        print(
            "[e2 r%d] %s/%s F=%s R=%s CP=%s %dms%s"
            % (
                run_no,
                row["run"],
                row["id"],
                f_score,
                r_score,
                cp_score,
                rec["latency_ms"],
                " ERR=" + rec["error"][:80] if rec["error"] else "",
            ),
            flush=True,
        )
        return rec


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--contexts", default=os.path.join(HERE, "contexts.json"))
    ap.add_argument("--out", default=os.path.join(HERE, "results_e2.jsonl"))
    ap.add_argument("--runs", type=int, default=2)
    ap.add_argument("--conc", type=int, default=6)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dump-io", default=None)
    ap.add_argument("--only", default="", help="comma-separated run:id filter")
    ap.add_argument("--max-tokens", type=int, default=8192)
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
    get_embedding()  # warm up before concurrency
    print("items=%d runs=%d conc=%d out=%s" % (len(rows), args.runs, args.conc, args.out), flush=True)

    sem = asyncio.Semaphore(args.conc)
    lock = asyncio.Lock()
    t0 = time.time()
    dump_io = [] if args.dump_io else None
    with open(args.out, "w", encoding="utf-8") as fh:
        tasks = []
        for run_no in range(1, args.runs + 1):
            for row in rows:
                tasks.append(
                    eval_item(row, run_no, sem, lock, fh, dump_io, args.max_tokens)
                )
        results = await asyncio.gather(*tasks, return_exceptions=True)
    if dump_io is not None:
        with open(args.dump_io, "w", encoding="utf-8") as fh:
            for d in dump_io:
                fh.write(json.dumps(d, ensure_ascii=False) + "\n")
        print("dumped io ->", args.dump_io, len(dump_io), flush=True)
    errs = [r for r in results if isinstance(r, BaseException)]
    print(
        "DONE items=%d elapsed=%.1fs exc=%d" % (len(rows), time.time() - t0, len(errs)),
        flush=True,
    )
    for e in errs[:5]:
        print("EXC:", "".join(traceback.format_exception_only(type(e), e))[:300], flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
