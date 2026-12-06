# -*- coding: utf-8 -*-
"""W3-2 索引扩编 · 第 5 步：把逐条结果整理成报告用的表格与诊断。

    python _wp10_index/analyze_details.py

输出：
  _wp10_index/verify/details-needs.md    47 条 needs 前后对照
  _wp10_index/verify/details-rebuilt.md  53 条 rebuilt 防回退对照
  _wp10_index/verify/details-additions.md 45 篇新增文档清单
  _wp10_index/verify/details-diagnostics.json 切片未命中诊断
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
V = HERE / "verify"
S3 = HERE.parent

sys.path.insert(0, str(S3 / "_cache" / "s1kb"))
sys.path.insert(0, str(S3 / "_wp10_gold"))
import goldlib as G  # noqa: E402


def load(tag: str) -> dict[str, dict]:
    p = V / f"recall-{tag}.jsonl"
    return {json.loads(l)["id"]: json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()}


def main() -> int:
    old, new = load("old"), load("new")
    adds = {
        json.loads(l)["doc_id"]: json.loads(l)
        for l in (HERE / "corpus-additions.jsonl").read_text("utf-8").splitlines()
        if l.strip()
    }
    man = json.loads((HERE / "additions-manifest.json").read_text("utf-8"))
    ev2doc = {}
    for d in man["docs"]:
        for eid in d["evidence_ids"]:
            ev2doc[eid] = d

    # ---------------- 45 篇新增清单 ----------------
    lines = [
        "| doc_id | 篇名 | 类型 | 正文字数 | 切片 | 来源 | 依赖的 evidence id |",
        "|---|---|---|---|---|---|---|",
    ]
    for did in sorted(adds):
        a = adds[did]
        rel = [e for e, d in ev2doc.items() if d["doc_id"] == did]
        src = "缓存复用" if a["source"].startswith("fetched-cache") else "现场抓取"
        lines.append(
            f"| {did} | {a['title']} | {a['doc_type']} | {a['chars']} | "
            f"{len(a['text'])} 字 | {src} | {', '.join(sorted(rel))} |"
        )
    (V / "details-additions.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---------------- needs 47 ----------------
    needs = [(i, new[i]) for i in sorted(new) if new[i].get("tier") == "needs_corpus_add"]
    lines = [
        "| id | 问题 | 金标文件（新增 doc） | 文件@3 前→后 | 文件@5 前→后 | 切片@3 前→后 | 新索引首命中 | 切片首命中 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    miss_quote = []
    for i, r in needs:
        o = old[i]
        gd = ",".join(r.get("gold_doc_ids") or [])
        ff = r["first_file_rank"] or "-"
        fq = r["first_quote_rank"] or "-"
        lines.append(
            f"| {i} | {r['query']} | {gd} | {int(o['file_hit@3'])}→{int(r['file_hit@3'])} | "
            f"{int(o['file_hit@5'])}→{int(r['file_hit@5'])} | {int(o['quote_hit@3'])}→{int(r['quote_hit@3'])} | "
            f"{ff} | {fq} |"
        )
        if not r["quote_hit@5"]:
            miss_quote.append(i)
    (V / "details-needs.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---------------- rebuilt 53 ----------------
    reb = [(i, new[i]) for i in sorted(new) if new[i].get("tier") == "rebuilt"]
    lines = [
        "| id | 问题 | 金标 doc_id | 文件@3 前→后 | 文件@5 前→后 | 切片@3 前→后 | 切片@5 前→后 | 文件首命中 前→后 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for i, r in reb:
        o = old[i]
        gd = ",".join(r.get("gold_doc_ids") or [])
        lines.append(
            f"| {i} | {r['query']} | {gd} | {int(o['file_hit@3'])}→{int(r['file_hit@3'])} | "
            f"{int(o['file_hit@5'])}→{int(r['file_hit@5'])} | {int(o['quote_hit@3'])}→{int(r['quote_hit@3'])} | "
            f"{int(o['quote_hit@5'])}→{int(r['quote_hit@5'])} | "
            f"{o['first_file_rank'] or '-'}→{r['first_file_rank'] or '-'} |"
        )
    (V / "details-rebuilt.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    # ---------------- 诊断：needs 里切片未命中的 6 条 ----------------
    ev = [
        json.loads(l)
        for l in (S3 / "_wp10_gold" / "citation-evidence.jsonl").read_text("utf-8").splitlines()
        if l.strip()
    ]
    quotes_by_id: dict[str, list[str]] = {}
    for r in ev:
        if r.get("quote"):
            quotes_by_id.setdefault(r["id"], []).append(r["quote"])

    diag = []
    for i in miss_quote:
        r = new[i]
        doc = (r.get("gold_doc_ids") or [""])[0]
        a = adds.get(doc, {})
        flat_doc = G.flat(a.get("text", ""))
        qinfo = []
        for q in quotes_by_id.get(i, []):
            fq = G.flat(q)
            own_chunks = [
                h["rank"] for h in r["hits"] if h["doc_id"] == doc and fq and fq in G.flat(h["text"])
            ]
            qinfo.append(
                {
                    "quote_head": q[:48],
                    "in_whole_doc": bool(fq) and fq in flat_doc,
                    "in_a_recalled_chunk_of_that_doc": own_chunks,
                    "split_by_chunking": (bool(fq) and fq in flat_doc and not own_chunks),
                    "quote_chars": len(fq),
                }
            )
        doc_chunks = [
            {
                "rank": h["rank"],
                "chunk_id": h["chunk_id"],
                "text_len": len(h["text"]),
                "quote_hit": h["quote_hit"],
                "head": h["text"][:60],
            }
            for h in r["hits"]
            if h["doc_id"] == doc
        ]
        diag.append(
            {
                "id": i,
                "query": r["query"],
                "gold_doc": doc,
                "doc_text_chars": len(a.get("text", "")),
                "first_file_rank": r["first_file_rank"],
                "quotes": qinfo,
                "recalled_same_doc_chunks": doc_chunks,
            }
        )
    (V / "details-diagnostics.json").write_text(
        json.dumps(diag, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"needs={len(needs)} rebuilt={len(reb)} adds={len(adds)} quote_miss={len(miss_quote)}")
    print("quote_miss ids:", miss_quote)
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
