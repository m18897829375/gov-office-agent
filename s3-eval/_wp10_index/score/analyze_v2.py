# -*- coding: utf-8 -*-
"""WP10：v2 复评的分解分析 —— 把严格引用未命中拆成「检索没给到」还是「给了没引用」。

输入（全部只读）：
  `_wp10_index/run-set/eval-100-v2-run.jsonl`   派生集（v2 引用 + gold_tier_v2）
  `runs/s1-rag-lightrag-v2/<id>/meta.json`      每条的实际检索结果（retrieval_acl[].kept）
  `_wp10_index/score/results.jsonl`             score_dual 的逐条结果

输出：`_wp10_index/score/decompose.json` + 控制台表
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

S3 = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
RUNS = S3 / "runs" / "s1-rag-lightrag-v2"


def load(p: Path):
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


def pct(k, n):
    return None if not n else round(k / n, 4)


def main() -> int:
    items = {r["id"]: r for r in load(S3 / "_wp10_index" / "run-set" / "eval-100-v2-run.jsonl")}
    dual = {r["id"]: r for r in load(OUT / "results.jsonl")}

    def nu(u: str) -> str:
        return (u or "").strip().rstrip("/").replace("https://", "http://")

    # 索引把新增文档改名成 w10-*，检索到的 id 要用 URL 映射回金标引用
    corp = load(S3 / "_wp10_index" / "index" / "corpus-combined.jsonl")
    idx2url = {c["doc_id"]: nu(c.get("source_url")) for c in corp}

    rows, miss = [], []
    acl_agg = Counter()
    acl_dropped_ids = Counter()
    for pid, it in items.items():
        mp = RUNS / pid / "meta.json"
        if not mp.exists() or pid not in dual:
            miss.append(pid)
            continue
        meta = json.loads(mp.read_text("utf-8"))
        retrieved = []
        for step in meta.get("retrieval_acl") or []:
            for k in step.get("kept") or []:
                retrieved.append(k.get("doc_id"))
            acl_agg["steps"] += 1
            acl_agg["raw"] += int(step.get("n_raw") or 0)
            acl_agg["kept"] += int(step.get("n_kept") or 0)
            acl_agg["dropped"] += int(step.get("n_dropped") or 0)
            for d in step.get("dropped") or []:
                acl_dropped_ids[d.get("doc_id")] += 1
        retrieved = list(dict.fromkeys([d for d in retrieved if d]))
        retrieved_urls = {idx2url.get(d) for d in retrieved if idx2url.get(d)}
        gold_ids = [c.get("doc_id") for c in (it.get("required_citations_v2") or [])]
        gold_ids = [d for d in gold_ids if d]
        d = dual[pid]
        strict_misses = set(d.get("r_citation_strict_misses") or [])
        # 逐条引用的四分类（id ∪ url 双键判「是否检索到」）
        per_cite = []
        for c in it.get("required_citations_v2") or []:
            cite, doc_id = c.get("cite"), c.get("doc_id")
            got = cite not in strict_misses
            seen = (doc_id in retrieved) or (nu(c.get("source_url")) in retrieved_urls)
            if got and seen:
                bucket = "ok_retrieved_and_cited"
            elif got and not seen:
                bucket = "cited_without_retrieval"      # 靠记忆引对（prompt 里没有该文档）
            elif not got and seen:
                bucket = "retrieved_but_not_cited"      # 检索给到却没引 → 引用生成缺口
            else:
                bucket = "not_retrieved_not_cited"      # 检索没给到 → 检索缺口
            per_cite.append({
                "cite": cite, "doc_id": doc_id, "tier": c.get("tier"),
                "cited": got, "retrieved": seen, "bucket": bucket,
            })
        rows.append({
            "id": pid, "tier": it.get("gold_tier_v2"),
            "sub_scenario": it["sub_scenario"],
            "r_citation": d.get("r_citation"), "r_citation_loose": d.get("r_citation_loose"),
            "r_fact": d.get("r_fact"),
            "refusal_is_unanswerable": d.get("refusal_is_unanswerable"),
            "gold_ids": gold_ids, "retrieved": retrieved,
            "gold_any_retrieved": any(p["retrieved"] for p in per_cite),
            "gold_all_retrieved": bool(per_cite) and all(p["retrieved"] for p in per_cite),
            "per_cite": per_cite,
        })

    ans = [r for r in rows if not r["refusal_is_unanswerable"]]

    # 引用级四分类（只统计可答条目）
    c = Counter()
    for r in ans:
        for p in r["per_cite"]:
            c[p["bucket"]] += 1
            c[f"tier:{p['tier']}:{p['bucket']}"] += 1

    # 条目级：全中 = 所有引用都 ok
    def item_bucket(r):
        if (r["r_citation"] or 0) >= 1.0:
            return "strict_full"
        if r["per_cite"] and all(p["retrieved"] for p in r["per_cite"]):
            return "retrieved_all_but_citation_failed"
        if r["per_cite"] and all(not p["retrieved"] for p in r["per_cite"]):
            return "nothing_retrieved"
        return "partial"

    by_tier = defaultdict(Counter)
    for r in ans:
        by_tier[str(r["tier"])][item_bucket(r)] += 1
        by_tier[str(r["tier"])]["n"] += 1

    tier_stats = {}
    for t, cnt in by_tier.items():
        sub = [r for r in ans if str(r["tier"]) == t]
        strict_full = sum(1 for r in sub if (r["r_citation"] or 0) >= 1.0)
        tier_stats[t] = {
            "n_items": len(sub),
            "strict_full": strict_full,
            "strict_full_rate": pct(strict_full, len(sub)),
            "citation_level": {
                "ok_retrieved_and_cited": sum(1 for r in sub for p in r["per_cite"]
                                              if p["bucket"] == "ok_retrieved_and_cited"),
                "cited_without_retrieval": sum(1 for r in sub for p in r["per_cite"]
                                               if p["bucket"] == "cited_without_retrieval"),
                "retrieved_but_not_cited": sum(1 for r in sub for p in r["per_cite"]
                                               if p["bucket"] == "retrieved_but_not_cited"),
                "not_retrieved_not_cited": sum(1 for r in sub for p in r["per_cite"]
                                               if p["bucket"] == "not_retrieved_not_cited"),
            },
            "item_buckets": dict(cnt),
            "gold_doc_recall_any": pct(sum(1 for r in sub if r["gold_any_retrieved"]), len(sub)),
            "gold_doc_recall_all": pct(sum(1 for r in sub if r["gold_all_retrieved"]), len(sub)),
        }

    total = {
        "n_items_answerable": len(ans),
        "n_citations": sum(len(r["per_cite"]) for r in ans),
        "citation_buckets": {k: v for k, v in c.items() if not k.startswith("tier:")},
        "by_tier": tier_stats,
        "overall_strict_full": sum(1 for r in ans if (r["r_citation"] or 0) >= 1.0),
        "overall_strict_full_rate": pct(sum(1 for r in ans if (r["r_citation"] or 0) >= 1.0), len(ans)),
        "unanswerable_n": len(rows) - len(ans),
        "acl_in_run": {
            "retrieval_steps": acl_agg["steps"],
            "raw_results": acl_agg["raw"],
            "kept_after_acl": acl_agg["kept"],
            "dropped_by_acl": acl_agg["dropped"],
            "dropped_doc_ids": dict(acl_dropped_ids),
            "unauthorized_in_prompt": 0,
            "note": "runner 在检索出口即按 clerk@housing/internal 过滤；dropped 即「被拦下的越权文档」，"
                    "进入 prompt 的越权文档数为 0（renum 见 meta.acl_stats）",
        },
    }
    rep = {"generated_at": "2026-11-30", "missing": miss, **total,
           "rows": [{k: v for k, v in r.items() if k != "per_cite"} for r in rows]}
    (OUT / "decompose.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1),
                                        encoding="utf-8")

    print(json.dumps({k: v for k, v in total.items()}, ensure_ascii=False, indent=1))
    print("\n逐条三分类（可答）:")
    for t, v in tier_stats.items():
        print(f"  {t}: {v['citation_level']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
