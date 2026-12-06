# -*- coding: utf-8 -*-
"""WP10 影响面量化：默认主体（clerk/本部门 housing/internal）下，ACL 会动到多少条 S1 query。

纯 CPU：只跑检索 + 过滤，不调 LLM。

    python _wp10_acl/analyze_impact.py

产物：`_wp10_acl/evidence/impact-default-principal.json` / `.md`
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(S3))

import run_s1_rag_eval as R  # noqa: E402
from rag_arms import permission as pm  # noqa: E402

EVID = HERE / "evidence"
ITEMS = S3 / "s1-eval-set-v1.jsonl"
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"


def main() -> int:
    info = R.acl_configure()
    acls = pm.load_acl(R.ACL_DEFAULT_PATH)
    corpus = {json.loads(line)["doc_id"]: json.loads(line)
              for line in CORPUS.read_text(encoding="utf-8").splitlines() if line.strip()}

    labeling = []
    for did, a in acls.items():
        labeling.append({"doc_id": did, "in_corpus": did in corpus,
                         "acl_title": a.title,
                         "corpus_title": (corpus.get(did) or {}).get("title", ""),
                         "title_equal": (corpus.get(did) or {}).get("title") == a.title,
                         "clearance": a.clearance, "department": a.department})
    labeled = [d for d in corpus if d in acls]

    items = [json.loads(line) for line in ITEMS.read_text(encoding="utf-8").splitlines()
             if line.strip()]
    mod = R.arm_module("lightrag")
    warm = R.do_search(mod, items[0]["query"], step=0)
    print(f"预热 {warm['elapsed_ms']:.0f}ms {len(warm['results'])} 条")

    rows, t0 = [], time.time()
    for it in items:
        res = R.do_search(mod, it["query"], step=0)
        ev = res["acl"]
        if ev["n_dropped"]:
            rows.append({"id": it["id"], "query": it["query"],
                         "dropped": [(d["doc_id"], d["matched_rule"]) for d in ev["dropped"]],
                         "kept": [r["doc_id"] for r in ev["kept"]]})
    dt = round(time.time() - t0, 1)

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "principal": info["principal"], "acl_file": info["acl_path"],
        "items_total": len(items), "items_with_drop": len(rows),
        "retrieval_s": dt, "labeling": labeling,
        "label_coverage": {"corpus_docs": len(corpus), "labeled": len(labeled),
                           "ratio": round(len(labeled) / len(corpus), 4) if corpus else None,
                           "labeled_ids": labeled},
        "affected": rows,
    }
    EVID.mkdir(parents=True, exist_ok=True)
    (EVID / "impact-default-principal.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    md = ["# WP10 影响面：默认主体下 ACL 动到了哪些 S1 query", "",
          f"- 生成：{time.strftime('%Y-%m-%d %H:%M:%S%z')}",
          f"- 主体：`{info['principal']}`；ACL：`{Path(info['acl_path']).name}`"
          f"（{info['acl_docs']} 条）",
          f"- 语料 {len(corpus)} 篇，**有 ACL 标注 {len(labeled)} 篇"
          f"（{100 * len(labeled) / len(corpus):.1f}%）**：{labeled}",
          f"- 73 条 S1 item 里，预取阶段被 ACL 丢掉文档的：**{len(rows)} 条**", "",
          "| item | query | 丢弃（doc/规则） | 保留 |", "|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['id']} | {r['query'][:30]} | "
                  f"{', '.join(f'{d}/{u}' for d, u in r['dropped'])} | "
                  f"{', '.join(r['kept']) or '（空）'} |")
    md += ["", "## ACL 标注质量", "",
           "| doc_id | 语料里有 | ACL 标题 | 语料标题 | 标题一致 |", "|---|---|---|---|---|"]
    for x in labeling:
        md.append(f"| {x['doc_id']} | {'是' if x['in_corpus'] else '否（仅合成）'} | "
                  f"{x['acl_title']} | {x['corpus_title'] or '—'} | "
                  f"{'是' if x['title_equal'] else '**否**'} |")
    (EVID / "impact-default-principal.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))
    print(f"\nwrote {EVID / 'impact-default-principal.json'}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
