# -*- coding: utf-8 -*-
"""Probe fastembed availability + Chinese embedding model list."""
import sys

sys.stdout.reconfigure(encoding="utf-8")

try:
    import fastembed
    from fastembed import TextEmbedding
except Exception as e:  # noqa: BLE001
    print("fastembed import failed:", repr(e))
    raise SystemExit(1)

print("fastembed", getattr(fastembed, "__version__", "?"))
models = TextEmbedding.list_supported_models()
names = [m.get("model") for m in models]
print("n_supported", len(names))
cands = [m for m in names if "zh" in (m or "").lower()]
print("zh models:", cands)
for m in models:
    if m.get("model") in (
        "BAAI/bge-small-zh-v1.5",
        "BAAI/bge-base-zh-v1.5",
        "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
    ):
        print("META", {k: m[k] for k in ("model", "dim", "size_in_GB") if k in m})

want = "BAAI/bge-small-zh-v1.5"
if want in names:
    print("loading", want)
    emb = TextEmbedding(model_name=want)
    vecs = list(emb.embed(["老旧小区更换电梯能否动用维修资金？", "更换电梯可以使用住宅专项维修资金吗"]))
    print("dim", len(vecs[0]))
    import numpy as np

    a, b = np.array(vecs[0]), np.array(vecs[1])
    print("cosine_sim", float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b))))
else:
    print("WANT NOT AVAILABLE")
