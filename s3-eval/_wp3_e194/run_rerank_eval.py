# -*- coding: utf-8 -*-
"""WP3 / E193：LightRAG 臂 rerank 前后对比（法规 grade2 召回@k，两套 query 集）。

做什么
------
1. **基线复算**：从 `_cache/s1kb/l1cache/l1_lightrag.jsonl`（E1–E4 那次 L1 bench
   的原始落盘，只读）重建基线 top-3，复算法规 grade2 pair 召回@3，核对
   报告里的 62.1% / 55.2%。
2. **同进程实跑**：对 53 原 query + 106 改写 query，各取向量候选池 20 块，
   分别按「向量序」与「cross-encoder 重排序」截断到 k=1/3/5，算：
   - 法规 grade2 pair 召回@k（主指标）
   - grade2 任一命中@k（hit@k）
   - 法规 query 级召回@k
3. **配对检验**：pair 级 2×2 表 + McNemar 精确检验（二项）+ bootstrap 95% CI。
4. **逐条明细**：重排后 top-3 集合/顺序变化、金标法规对的进出。

用法
----
    python _wp3_e194/run_rerank_eval.py            # 全量（约 3–5 分钟）
    python _wp3_e194/run_rerank_eval.py --limit 6  # 冒烟

产物（只写 _wp3_e194/）
----
    recall_raw.jsonl     每条 query 的候选池、两种排序、命中明细
    recall_summary.json  汇总指标 + 检验
    recall.md            人读报告
"""
from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
KB = S3 / "_cache" / "s1kb"
OUT = S3 / "_wp3_e194"
GOLD = S3 / "s1-rag-gold.jsonl"
PARA = S3 / "s1-rag-queries-paraphrase.jsonl"
CORPUS = KB / "corpus.jsonl"
L1CACHE = KB / "l1cache" / "l1_lightrag.jsonl"
EVALSET = S3 / "s1-eval-set-v1.jsonl"

sys.path.insert(0, str(S3))
import rag_arms.arm_lightrag as arm  # noqa: E402

KS = (1, 3, 5)


def load_jsonl(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text("utf-8").splitlines() if l.strip()]


def norm_url(u: str) -> str:
    u = (u or "").strip()
    return u[:-1] if u.endswith("/") else u


def norm_title(t: str) -> str:
    return "".join((t or "").split())


class Corpus:
    def __init__(self) -> None:
        docs = load_jsonl(CORPUS)
        self.by_id = {d["doc_id"]: d for d in docs}
        self.by_url = {norm_url(d["source_url"]): d["doc_id"] for d in docs}
        self.by_title = {norm_title(d["title"]): d["doc_id"] for d in docs}

    def resolve(self, hit: dict) -> str:
        did = hit.get("doc_id")
        if did and did in self.by_id:
            return did
        did = self.by_url.get(norm_url(hit.get("url")))
        if did:
            return did
        return self.by_title.get(norm_title(hit.get("title")), "?")


def build_queries() -> tuple[list[dict], list[dict]]:
    gold = load_jsonl(GOLD)
    evalset = {i["id"]: i for i in load_jsonl(EVALSET)}
    orig = []
    for r in gold:
        g2 = [d["doc_id"] for d in r["gold_docs"] if d["grade"] == 2]
        item = evalset.get(r["query_id"], {})
        orig.append({
            "qid": r["query_id"], "set": "orig", "variant": "",
            "query": r["query"], "g2": g2,
            "reg_g2": [d for d in g2 if d.startswith("reg-")],
            "self_g2": [d for d in g2 if d.startswith("qa-")],
            "answerability": r.get("answerability", ""),
            "sub_scenario": item.get("sub_scenario", ""),
        })
    by_qid = {o["qid"]: o for o in orig}
    para = []
    for p in load_jsonl(PARA):
        base = by_qid.get(p["query_id"])
        if not base:
            continue
        para.append({**base, "set": "para", "variant": p.get("variant", ""),
                     "query": p["query_para"]})
    return orig, para


# --------------------------------------------------------------------------- #
# 指标
# --------------------------------------------------------------------------- #
def metrics(rows: list[dict], order_key: str, k: int) -> dict:
    n = len(rows)
    hit = 0
    self_hit = 0
    reg_pairs = 0
    reg_pair_hit = 0
    reg_q = 0
    reg_q_hit = 0
    mrr = 0.0
    for r in rows:
        got = [d for d in r[order_key][:k]]
        g2 = set(r["g2"])
        if g2 & set(got):
            hit += 1
        if set(r["self_g2"]) & set(got):
            self_hit += 1
        if r["reg_g2"]:
            reg_q += 1
            hits = [d for d in r["reg_g2"] if d in got]
            reg_pairs += len(r["reg_g2"])
            reg_pair_hit += len(hits)
            reg_q_hit += 1 if hits else 0
        for i, d in enumerate(got, 1):
            if d in g2:
                mrr += 1.0 / i
                break
    return {
        "n": n, "k": k,
        "hit": round(hit / n, 4) if n else None,
        "self_hit": round(self_hit / n, 4) if n else None,
        "mrr": round(mrr / n, 4) if n else None,
        "reg_pair_recall": round(reg_pair_hit / reg_pairs, 4) if reg_pairs else None,
        "reg_pair_hit": reg_pair_hit, "reg_pair_n": reg_pairs,
        "reg_query_recall": round(reg_q_hit / reg_q, 4) if reg_q else None,
        "reg_query_hit": reg_q_hit, "reg_query_n": reg_q,
    }


def pair_flags(rows: list[dict], order_key: str, k: int) -> list[tuple[str, str, str, bool]]:
    """展开成 (set, qid, reg_doc, hit) 的 pair 级长表，用于配对检验。"""
    out = []
    for r in rows:
        got = set(r[order_key][:k])
        for d in r["reg_g2"]:
            out.append((r["set"], r["qid"] + "|" + r["variant"], d, d in got))
    return out


def mcnemar_exact(b: int, c: int) -> dict:
    """配对二分类 McNemar：b=前中后不中，c=前不中后中。返回精确二项 p。"""
    n = b + c
    if n == 0:
        return {"b": b, "c": c, "p": 1.0, "note": "无 discordant pair"}
    # 双侧精确二项（p=0.5）
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    p = min(1.0, 2 * tail)
    return {"b": b, "c": c, "p_onesided": round(tail, 6), "p": round(p, 6),
            "n_discordant": n}


def bootstrap_ci(flags: list[bool], n_boot: int = 2000, seed: int = 42) -> dict:
    """pair 级召回的 bootstrap 95% CI（对 pair 重采样）。"""
    if not flags:
        return {}
    rnd = random.Random(seed)
    n = len(flags)
    obs = sum(flags) / n
    vals = []
    for _ in range(n_boot):
        s = sum(flags[rnd.randrange(n)] for _ in range(n))
        vals.append(s / n)
    vals.sort()
    return {"point": round(obs, 4),
            "ci95": [round(vals[int(0.025 * n_boot)], 4),
                     round(vals[int(0.975 * n_boot) - 1], 4)],
            "n_boot": n_boot}


def vec_order(row: dict) -> list[str]:
    return [c["doc_id"] for c in sorted(row["cand"], key=lambda c: c["rank_vec"])]


def rerank_order(row: dict) -> list[str]:
    return [c["doc_id"] for c in sorted(row["cand"],
                                        key=lambda c: c.get("rank_rerank", 10 ** 6))]


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条（冒烟）")
    ap.add_argument("--pool", type=int, default=20)
    ap.add_argument("--out", default=str(OUT))
    ap.add_argument("--reuse-raw", default="",
                    help="复用已有 recall_raw.jsonl 重算指标（不重新调臂/不加载模型）")
    args = ap.parse_args()
    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)

    corpus = Corpus()
    orig, para = build_queries()
    queries = orig + para
    if args.limit:
        queries = queries[:args.limit]

    # ---------- 1. 基线复算（读历史 l1cache，只读） ----------
    cache = {}
    if L1CACHE.exists():
        for line in L1CACHE.read_text("utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            cache[(r["set"], r["qid"], r.get("variant") or "")] = r["res"]["results"]
    base_rows = []
    for q in queries:
        got = cache.get((q["set"], q["qid"], q["variant"]), None)
        docs = [corpus.resolve(h) for h in got] if got is not None else []
        base_rows.append({**q, "hist_top": docs, "hist_found": got is not None})
    hist_metrics = {}
    for set_key in ("orig", "para"):
        rs = [r for r in base_rows if r["set"] == set_key]
        if rs:
            hist_metrics[set_key] = {k: metrics(rs, "hist_top", k) for k in KS}

    # ---------- 2. 实跑：候选池 + 重排（或复用落盘结果） ----------
    if args.reuse_raw:
        qmap = {(q["set"], q["qid"], q["variant"]): q for q in queries}
        rows = []
        for line in Path(args.reuse_raw).read_text("utf-8").splitlines():
            if not line.strip():
                continue
            raw = json.loads(line)
            base = qmap.get((raw["set"], raw["qid"], raw.get("variant") or ""), {})
            r = {**base, **raw}
            r["cand"] = r["candidates"]
            r["hist_found"] = bool(r.get("hist_top"))
            r["vec_top"] = vec_order(r)
            r["rr_top"] = rerank_order(r)
            rows.append(r)
        h = {"reused": str(args.reuse_raw)}
        print(f"[reuse] {len(rows)} 行 <- {args.reuse_raw}", flush=True)
    else:
        h = arm.health()
        print("[health]", json.dumps(h, ensure_ascii=False), flush=True)
        rows, t_all = [], time.perf_counter()
        for i, q in enumerate(queries, 1):
            t0 = time.perf_counter()
            res = arm.search_candidates(q["query"], pool=args.pool, rerank=True)
            ms = (time.perf_counter() - t0) * 1000
            cand = res["results"]
            row = {**q, "cand": cand, "error": res["error"],
                   "rerank_error": res.get("rerank_error") or "",
                   "elapsed_ms": round(ms, 1),
                   "hist_found": base_rows[i - 1]["hist_found"],
                   "hist_top": base_rows[i - 1]["hist_top"]}
            row["vec_top"] = vec_order(row)
            row["rr_top"] = rerank_order(row)
            rows.append(row)
            if i % 20 == 0 or i == len(queries):
                print(f"  {i}/{len(queries)} {time.perf_counter() - t_all:.0f}s "
                      f"last={ms:.0f}ms err={sum(1 for r in rows if r['error'])}",
                      flush=True)

    # 基线一致性：向量序 top-3 vs 历史 l1cache top-3
    same3 = sum(1 for r in rows if r["vec_top"][:3] == r["hist_top"][:3])
    same_set3 = sum(1 for r in rows
                    if set(r["vec_top"][:3]) == set(r["hist_top"][:3]))
    n_cmp = sum(1 for r in rows if r["hist_found"])

    # ---------- 3. 指标 ----------
    summary = {
        "meta": {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "arm": "lightrag",
            "rerank_model": arm.RERANK_MODEL,
            "rerank_pool": args.pool,
            "queries": {"orig": sum(1 for q in queries if q["set"] == "orig"),
                        "para": sum(1 for q in queries if q["set"] == "para")},
            "vectors": "bge-small-zh-v1.5 (512d), LightRAG naive 模式",
            "baseline_source": str(L1CACHE),
            "baseline_repro": {
                "compared": n_cmp, "top3_identical_order": same3,
                "top3_identical_set": same_set3,
                "note": "实跑候选池 20 的向量序 top-3 与 E1–E4 历史 l1cache top-3 的一致性",
            },
            "errors": sum(1 for r in rows if r["error"]),
            "rerank_errors": sorted({r["rerank_error"] for r in rows if r["rerank_error"]}),
            "elapsed_ms_p50": round(statistics.median([r["elapsed_ms"] for r in rows]), 1),
            "elapsed_ms_p95": round(sorted(r["elapsed_ms"] for r in rows)[
                max(0, int(0.95 * len(rows)) - 1)], 1),
        },
        "baseline_hist": hist_metrics,
        "sets": {},
    }

    for set_key in ("orig", "para"):
        rs = [r for r in rows if r["set"] == set_key]
        if not rs:
            continue
        block = {"n_queries": len(rs),
                 "hist": hist_metrics.get(set_key, {}),
                 "vec": {k: metrics(rs, "vec_top", k) for k in KS},
                 "rerank": {k: metrics(rs, "rr_top", k) for k in KS},
                 "delta": {}, "significance": {}, "changes": {}}
        for k in (3, 5):
            vb = pair_flags(rs, "vec_top", k)
            rb = pair_flags(rs, "rr_top", k)
            vmap = {(s, q, d): hit for s, q, d, hit in vb}
            b = c = 0
            for s, q, d, hit in rb:
                pre = vmap[(s, q, d)]
                if pre and not hit:
                    b += 1
                elif hit and not pre:
                    c += 1
            block["significance"][f"k{k}"] = {
                "mcnemar": {**mcnemar_exact(b, c),
                            "b_pre_hit_post_miss": b, "c_pre_miss_post_hit": c},
                "bootstrap_vec": bootstrap_ci([f for *_x, f in vb]),
                "bootstrap_rerank": bootstrap_ci([f for *_x, f in rb]),
            }
            block["delta"][f"k{k}"] = {
                "reg_pair_recall_vec": metrics(rs, "vec_top", k)["reg_pair_recall"],
                "reg_pair_recall_rerank": metrics(rs, "rr_top", k)["reg_pair_recall"],
            }
        summary["sets"][set_key] = block

    # ---------- 4. 逐条变化明细 ----------
    changes = []
    for r in rows:
        v3, r3 = r["vec_top"][:3], r["rr_top"][:3]
        if v3 == r3:
            continue
        gained = [d for d in r3 if d not in v3]
        lost = [d for d in v3 if d not in r3]
        reg_gain = [d for d in gained if d in r["reg_g2"]]
        reg_lose = [d for d in lost if d in r["reg_g2"]]
        changes.append({
            "set": r["set"], "qid": r["qid"], "variant": r["variant"],
            "query": r["query"], "reg_g2": r["reg_g2"],
            "before": v3, "after": r3, "gained": gained, "lost": lost,
            "reg_gain": reg_gain, "reg_lose": reg_lose,
            "reg_hit_before": bool(set(v3) & set(r["reg_g2"])),
            "reg_hit_after": bool(set(r3) & set(r["reg_g2"])),
            "gained_docs": [{"doc_id": d, "title": corpus.by_id.get(d, {}).get("title", "")}
                            for d in gained],
        })
    summary["changes"] = {
        "n_queries_changed_top3": len(changes),
        "n_queries": len(rows),
        "reg_gain_queries": sum(1 for c in changes if c["reg_gain"]),
        "reg_lose_queries": sum(1 for c in changes if c["reg_lose"]),
        "items": changes,
    }

    (outdir / "recall_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    with (outdir / "recall_raw.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps({
                "set": r["set"], "qid": r["qid"], "variant": r["variant"],
                "query": r["query"], "reg_g2": r["reg_g2"], "g2": r["g2"],
                "self_g2": r["self_g2"],
                "answerability": r.get("answerability", ""),
                "sub_scenario": r.get("sub_scenario", ""),
                "error": r["error"], "rerank_error": r["rerank_error"],
                "elapsed_ms": r["elapsed_ms"], "hist_top": r["hist_top"],
                "candidates": [{k: c.get(k) for k in
                                ("doc_id", "title", "score", "vec_score",
                                 "rank_vec", "rank_rerank")} for c in r["cand"]],
            }, ensure_ascii=False) + "\n")

    print(json.dumps({s: {str(k2): summary["sets"][s]["rerank"][k2]
                          for k2 in (1, 3, 5)}
                      for s in summary["sets"]}, ensure_ascii=False, indent=1))
    print(f"\nwrote {outdir/'recall_summary.json'} / recall_raw.jsonl")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
