# -*- coding: utf-8 -*-
"""Dump relevant deepeval/ragas sources + template metadata to dump/."""
import inspect
import json
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dump")
os.makedirs(OUT, exist_ok=True)

import deepeval.metrics.faithfulness.faithfulness as fa
import deepeval.metrics.answer_relevancy.answer_relevancy as ar
import deepeval.metrics.g_eval.g_eval as ge
import deepeval.metrics.utils as mu

items = {
    "deepeval_faithfulness.py": fa,
    "deepeval_answer_relevancy.py": ar,
    "deepeval_g_eval.py": ge,
    "deepeval_metric_utils.py": mu,
}
for fn, mod in items.items():
    try:
        src = inspect.getsource(mod)
    except Exception as e:  # noqa: BLE001
        src = "ERR %r" % (e,)
    with open(os.path.join(OUT, fn), "w", encoding="utf-8") as fh:
        fh.write(src)
    print("wrote", fn, len(src))

print("FaithfulnessTemplate methods:", fa.FaithfulnessTemplate.__dict__.keys())
print("AnswerRelevancyTemplate methods:", ar.AnswerRelevancyTemplate.__dict__.keys())
import deepeval.metrics.g_eval.g_eval as ge2

print("GEvalTemplate in g_eval module:", [k for k in dir(ge2) if "Template" in k])

# bundled template json
tpl = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(fa.__file__))),
    "templates",
    "metrics",
    "templates.json",
)
tpl2 = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(fa.__file__)))),
    "templates",
    "metrics",
    "templates.json",
)
for cand in (tpl, tpl2):
    print("cand", cand, os.path.exists(cand))
    if os.path.exists(cand):
        data = json.load(open(cand, encoding="utf-8"))
        keys = list(data) if isinstance(data, dict) else None
        print("top keys sample:", keys[:10] if keys else type(data))
        for cls in ("FaithfulnessMetric", "AnswerRelevancyMetric", "GEval"):
            sub = data.get("metrics", data).get(cls) if isinstance(data, dict) else None
            if sub:
                with open(os.path.join(OUT, "tpl_%s.json" % cls), "w", encoding="utf-8") as fh:
                    json.dump(sub, fh, ensure_ascii=False, indent=1)
                print("dumped", cls, list(sub))
        break

# ragas sources
from ragas.metrics.collections import answer_relevancy as arcol
from ragas.metrics.collections import faithfulness as fcol

for fn, mod in {"ragas_faithfulness.py": fcol, "ragas_answer_relevancy.py": arcol}.items():
    src = inspect.getsource(mod)
    with open(os.path.join(OUT, fn), "w", encoding="utf-8") as fh:
        fh.write(src)
    print("wrote", fn, len(src))

import ragas.embeddings.base as eb

with open(os.path.join(OUT, "ragas_embeddings_base.py"), "w", encoding="utf-8") as fh:
    fh.write(inspect.getsource(eb))
print("wrote ragas_embeddings_base.py")
print("OUT", OUT)
