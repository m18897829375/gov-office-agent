# -*- coding: utf-8 -*-
"""语料并入后「索引重建」的计划与可行性校验（不建索引、不占 GPU、不联网）。

内容
----
1. 用 `_cache/s1kb/build_corpus.py` 的**同一套切块器**（reg_chunks / qa_chunks / drop_chrome /
   split_long）对 `corpus-v1.1/` 的 116 篇重新切块，得到应建块数；
2. 与既有实测产物对齐：
   - 原 71 篇 → `_cache/s1kb/chunks.jsonl` 的 2241 块
   - 新增 45 篇 → `_wp10_index/index/_build_stats.json` 的 `chunks_added_by_doc`（共 160 块）
   - 合计 → 2401 块，并与 `_wp10_index/index/chunks-combined.jsonl` 逐块（doc_id+text）比对
3. 打印重建命令与**实测**耗时基线（同一台机、CPU bge、vector-only）：
   71 篇 2241 块 = 97.7s；116 篇 2401 块 = 94.4s

为什么要它
----------
`--apply` 之后如果不先证明「这批语料切出来的块与既有索引产物一致」，
「重建索引」就只是个口头承诺。本脚本让这一步可复核、可回归。

用法
----
    python _wp11_merge\\plan_index.py            # 计划 + 对齐校验
    python _wp11_merge\\plan_index.py --strict   # 任何不一致直接 exit 1
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mlib as M  # noqa: E402

HERE = M.HERE
S3 = M.S3
V11 = HERE / "corpus-v1.1" / "corpus.jsonl"
KB = S3 / "_cache" / "s1kb"
KB_CHUNKS = KB / "chunks.jsonl"
REF_CHUNKS = S3 / "_wp10_index" / "index" / "chunks-combined.jsonl"
REF_STATS = S3 / "_wp10_index" / "index" / "_build_stats.json"
BASE_CORPUS = KB / "corpus.jsonl"
ADDITIONS = S3 / "_wp10_index" / "corpus-additions.jsonl"
BASE_STATS = KB / "corpus_stats.json"


def load_docs() -> tuple[list[dict], str]:
    """优先读已并入的 corpus-v1.1；未并入时用 merge_corpus 在内存里合（dry-run 也能算）。"""
    if V11.exists():
        return M.read_jsonl(V11), "corpus-v1.1/corpus.jsonl（已并入）"
    sys.path.insert(0, str(HERE))
    import merge_corpus as MC  # noqa: PLC0415

    built = MC.build()
    docs = [json.loads(x) for x in built["payload"]["corpus.jsonl"]]
    return docs, "内存合并（未并入，等价内容）"


def chunk_addition(doc: dict, mod) -> list[dict]:
    """与 `_wp10_index/build_index.py:chunk_addition` 同口径。"""
    lines = doc["text"].split("\n")
    out: list[dict] = []
    if doc["doc_type"] == "regulation":
        parts = [t.strip() for t, _kind in mod.reg_chunks(lines)]
    else:
        parts = []
        for g in mod.qa_chunks(lines, doc["title"]):
            t = "\n".join(mod.drop_chrome(g)).strip()
            parts.extend(mod.split_long(t, target=550, hard=750) if len(t) > 820 else [t])
    seq = 0
    for t in parts:
        if not t:
            continue
        out.append({"chunk_id": f"{doc['doc_id']}-c{seq + 1:03d}", "doc_id": doc["doc_id"],
                    "text": t, "seq": seq})
        seq += 1
    return out


def main() -> int:
    strict = "--strict" in sys.argv
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(KB))
    from build_corpus import drop_chrome, qa_chunks, reg_chunks, split_long  # noqa: PLC0415

    class _Mod:
        pass

    mod = _Mod()
    mod.drop_chrome, mod.qa_chunks = drop_chrome, qa_chunks
    mod.reg_chunks, mod.split_long = reg_chunks, split_long

    docs, src = load_docs()
    base_docs = [d for d in docs if not d["doc_id"].startswith("w10-")]
    add_docs = [d for d in docs if d["doc_id"].startswith("w10-")]
    base_chunk_rows = M.read_jsonl(KB_CHUNKS)
    new_chunks: list[dict] = []
    for d in add_docs:
        new_chunks.extend(chunk_addition(d, mod))

    ref_stats = json.loads(REF_STATS.read_text("utf-8"))
    per_doc = Counter(c["doc_id"] for c in new_chunks)
    want_per_doc = ref_stats.get("chunks_added_by_doc", {})

    print("=" * 78)
    print("索引重建计划（plan_index.py，不建索引）")
    print("=" * 78)
    print(f"  语料来源：{src}")
    print(f"  篇数：{len(docs)} = 原 {len(base_docs)} + 新增 {len(add_docs)}")
    print(f"  切块：原 {len(base_chunk_rows)}（沿用 _cache/s1kb/chunks.jsonl 实测）"
          f" + 新增 {len(new_chunks)}（本脚本按同口径现算）"
          f" = {len(base_chunk_rows) + len(new_chunks)}")
    print(f"  字符：{sum(len(d['text']) for d in docs)}"
          f"（原 {sum(len(d['text']) for d in base_docs)} + 新 {sum(len(d['text']) for d in add_docs)}）")

    checks: list[tuple[str, bool, str]] = []
    checks.append(("原语料 71 篇", len(base_docs) == 71, f"{len(base_docs)}"))
    checks.append(("新增语料 45 篇", len(add_docs) == 45, f"{len(add_docs)}"))
    checks.append(("原切块 2241 块", len(base_chunk_rows) == 2241, f"{len(base_chunk_rows)}"))
    checks.append(("新增切块 = 实测 160 块", len(new_chunks) == ref_stats.get("chunks_added"),
                   f"{len(new_chunks)} vs {ref_stats.get('chunks_added')}"))
    checks.append(("总块数 = 实测 2401", len(base_chunk_rows) + len(new_chunks) == ref_stats.get("chunks"),
                   f"{len(base_chunk_rows) + len(new_chunks)} vs {ref_stats.get('chunks')}"))
    diff_docs = {k: (per_doc.get(k, 0), v) for k, v in want_per_doc.items() if per_doc.get(k, 0) != v}
    extra_docs = {k: v for k, v in per_doc.items() if k not in want_per_doc}
    checks.append(("逐篇块数与实测一致", not diff_docs and not extra_docs,
                   f"不一致 {diff_docs or '{}'} 多出 {extra_docs or '{}'}"))
    if REF_CHUNKS.exists():
        ref = M.read_jsonl(REF_CHUNKS)
        ref_new = [r for r in ref if r["doc_id"].startswith("w10-")]
        a = Counter((r["doc_id"], r["text"]) for r in ref_new)
        b = Counter((r["doc_id"], r["text"]) for r in new_chunks)
        checks.append(("新增块正文与 chunks-combined 逐块一致", a == b,
                       f"ref {len(ref_new)} / mine {len(new_chunks)}，差异 {sum((a - b).values()) + sum((b - a).values())}"))
    print("-" * 78)
    ok = True
    for name, good, detail in checks:
        ok &= good
        print(f"  [{'PASS' if good else 'FAIL'}] {name:<28} {detail}")

    print("-" * 78)
    print("  重建命令（本轮不执行；执行会写索引目录，属「激活」动作）")
    print("    python _wp10_index\\build_index.py            # 读原 71 篇 + 补 45 篇，产物在 _wp10_index/index/")
    print("    # 若要让 corpus-v1.1 成为唯一语料源，把 build_index.py 的 KB 指向")
    print(f"    #   {V11.parent}")
    print("    #   （仅改路径，不改切块口径；本包不改该脚本，见 impact.md §5）")
    print("-" * 78)
    old_stats_p = S3 / "_wp10_index" / "index-old" / "lightrag" / "_build_stats.json"
    old_stats = json.loads(old_stats_p.read_text("utf-8")) if old_stats_p.exists() else {}
    print("  耗时基线（实测，CPU bge-small-zh-v1.5 512d，vector-only，calls_llm=0）")
    print(f"    71 篇 / {old_stats.get('chunks', len(base_chunk_rows))} 块："
          f"_wp10_index/index-old 实测 {old_stats.get('elapsed_s', '97.7')}s")
    print(f"    116 篇 / {ref_stats.get('chunks')} 块："
          f"{ref_stats.get('elapsed_s')}s（其中向量化 {ref_stats.get('embed_only_elapsed_s')}s）")
    print("    再加模型冷加载（首次约 10–20s）→ 端到端约 105–115s")
    print(f"  结论：{'PASS（语料已可灌库，块清单与既有索引产物一致）' if ok else 'FAIL'}")
    print("=" * 78)
    return 0 if (ok or not strict) else 1


if __name__ == "__main__":
    sys.exit(main())
