# -*- coding: utf-8 -*-
"""WP7：100 条结果的双口径评分（严格/宽松并列）+ 缺口分解。

严格口径**直接复用** `score_s1_eval_v2.py` 的函数（`citation_recall`），保证与项目口径一致；
宽松口径是本文件的归一化匹配，只用于解释严格口径的差额来自「写法」还是「真缺」。

用法：
  python _wp7_e198/score_dual.py \
    --items _wp7_e198/eval-100/eval-100-set.jsonl \
    --runs-root _wp7_e198/eval-100/runs/s1-rag-lightrag \
    --scored _wp7_e198/eval-100/agent-score-s1-100.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(S3))
import score_s1_eval_v2 as SV  # noqa: E402

OUT = Path(__file__).resolve().parent / "eval-100"
PUNCT = re.compile(r"[\s，。、；：,.;:!?！？\"“”'‘’·\-—_/\\|]")


def norm(s: str) -> str:
    s = (s or "").replace("《", "").replace("》", "")
    s = re.sub(r"[（(][^）)]*[）)]", "", s)
    s = re.sub(r"#.*$", "", s)
    return PUNCT.sub("", s)


def aliases(c: str) -> list[str]:
    """一个金标引用的可接受写法（宽松口径用）。"""
    base = norm(c)
    out = [base] if base else []
    if "·" in c:
        part = norm(c.split("·", 1)[1])
        if len(part) >= 4:
            out.append(part)
    raw = c.replace("《", "").replace("》", "").split("#")[0]
    if raw and raw != base:
        out.append(norm(raw))
    return [x for x in dict.fromkeys(out) if len(x) >= 4]


ART_TOKEN = re.compile(r"(第[零〇一二三四五六七八九十百千两\d]+条)|((?:^|[》\s])[一二三四五六七八九十]{1,3}、[^，。；]{0,30})")


def split_cite(c: str) -> tuple[str, str]:
    """把一条金标引用拆成 (文件名主干, 条款/章节标识)。

    支持三种写法（v1 与 v2 都有）：
      `住宅专项维修资金管理办法#第十八条`        （v1）
      `《住宅专项维修资金管理办法》第十八条`      （v2 法规）
      `《居住证如何办理？》`                     （v2 问答页，无条款）
      `《湖北省民政厅关于…的通知》二、切实做好…`  （v2 章节）
    """
    s = c.replace("《", "").replace("》", "")
    if "#" in s:
        base, _, art = s.partition("#")
        return base.strip(), art.strip()
    m = re.search(r"第[零〇一二三四五六七八九十百千两\d]+条", s)
    if m:
        return s[:m.start()].strip(), s[m.start():].strip()
    m = re.search(r"[一二三四五六七八九十]{1,3}、", s)
    if m and m.start() >= 6:  # 前半段像文件名的长度
        return s[:m.start()].strip(), s[m.start():].strip()
    return s.strip(), ""


def strict_citation(reqs: list[str], out: str) -> tuple[float | None, list[str], list[str]]:
    """严格口径：文件主干名 ∧ 条款/章节标识 都要出现在输出里（不去顺序、不要求相邻）。

    条款号的存在性判定用「同一句内」太苛刻，这里只要求标识字符串整体出现
    （去空白/标点后），与 v1 的 `#条款` 口径一致。
    """
    if not reqs:
        return None, [], []
    o = norm(out)
    hits, misses = [], []
    for c in reqs:
        base, art = split_cite(c)
        bn = norm(base)
        ok = bool(bn) and bn in o
        if ok and art:
            ok = norm(art) in o
        (hits if ok else misses).append(c)
    return round(len(hits) / len(reqs), 3), hits, misses


def loose_citation(reqs: list[str], out: str) -> tuple[float | None, list[str]]:
    """宽松口径：只要**文件主干名**出现即算（不看条款号），并允许简称/去括号。"""
    if not reqs:
        return None, []
    o = norm(out)
    hits = []
    for c in reqs:
        base, _art = split_cite(c)
        cands = [norm(base)]
        if "·" in base:
            cands.append(norm(base.split("·", 1)[1]))
        if any(a and len(a) >= 4 and a in o for a in cands):
            hits.append(c)
    return round(len(hits) / len(reqs), 3), hits


FILE_PAT = re.compile(r"《|办法|条例|规定|规范|通知|意见|细则|法$|法典|方案|决定|标准")


def kind_of(c: str) -> str:
    """与 `citation_ceiling.py` 同一分类（否则两处数字对不上）。"""
    if "·" in c or "问答" in c or "E线" in c:
        return "page"
    return "file" if FILE_PAT.search(c) else "page"


def mean(vals):
    vals = [v for v in vals if v is not None]
    return round(statistics.mean(vals), 4) if vals else None


def rate(vals, pred) -> tuple[int, int, float | None]:
    vals = [v for v in vals if v is not None]
    if not vals:
        return 0, 0, None
    k = sum(1 for v in vals if pred(v))
    return k, len(vals), round(k / len(vals), 4)


def block(rows: list[dict]) -> dict:
    cit = [r["r_citation"] for r in rows]
    clo = [r["r_citation_loose"] for r in rows]
    proj = [r["r_citation_project"] for r in rows]
    f = [r["r_fact_scored"] for r in rows]
    k1, n1, s_full = rate(cit, lambda v: v >= 1.0)
    k2, n2, l_full = rate(clo, lambda v: v >= 1.0)
    k3, n3, f_full = rate(f, lambda v: v >= 1.0)
    return {
        "n": len(rows),
        "r_citation_strict_mean": mean(cit),
        "r_citation_strict_full": f"{k1}/{n1} = {s_full}",
        "r_citation_strict_full_rate": s_full,
        "r_citation_loose_mean": mean(clo),
        "r_citation_loose_full": f"{k2}/{n2} = {l_full}",
        "r_citation_loose_full_rate": l_full,
        "r_citation_project_mean": mean(proj),
        "r_citation_project_n": sum(1 for v in proj if v is not None),
        "faith_strict_full_rate(全忠实)": f"{k3}/{n3} = {f_full}",
        "faith_strict_full_rate_v": f_full,
        "faith_loose_mean(r_fact)": mean(f),
        "r_fact_scored_n": n3,
        "r_fact_raw_mean": mean([r["r_fact"] for r in rows]),
        "ghost_items": sum(1 for r in rows if r.get("ghost_citations")),
        "r_num_traceable_mean": mean([r["r_num_traceable"] for r in rows]),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--items", default=str(OUT / "eval-100-set.jsonl"))
    ap.add_argument("--runs-root", default=str(OUT / "runs" / "s1-rag-lightrag"))
    ap.add_argument("--scored", default=str(OUT / "agent-score-s1-100.jsonl"))
    ap.add_argument("--out-dir", default="", help="产物目录（默认 eval-100；dry-run 时可另指）")
    a = ap.parse_args()
    od = Path(a.out_dir) if a.out_dir else OUT
    od.mkdir(parents=True, exist_ok=True)

    items = {i["id"]: i for i in
             (json.loads(l) for l in (S3 / a.items).read_text("utf-8").splitlines() if l.strip())}
    scored = {r["id"]: r for r in
              (json.loads(l) for l in (S3 / a.scored).read_text("utf-8").splitlines() if l.strip())}
    root = Path(a.runs_root)
    if not root.is_absolute():
        root = S3 / a.runs_root

    corpus = [json.loads(l) for l in (S3 / "_cache" / "s1kb" / "corpus.jsonl")
              .read_text("utf-8").splitlines() if l.strip()]
    corpus_titles = " ".join(str(d.get("title") or "") for d in corpus)
    mats = [json.loads(l) for l in (S3 / "_wp3_e194" / "index" / "s1b-materials.jsonl")
            .read_text("utf-8").splitlines() if l.strip()]
    mat_titles = " ".join(str(m.get("title") or "") for mm in mats for m in mm.get("materials", []))
    # v2 扩编索引的权威覆盖（若存在）：索引把新增文档改名成 w10-*，所以 doc_id 会错位，
    # 覆盖判定用「doc_id ∪ source_url」双键
    v2_corpus_p = S3 / "_wp10_index" / "index" / "corpus-combined.jsonl"

    def _nu(u: str) -> str:
        return (u or "").strip().rstrip("/").replace("https://", "http://")

    v2_ids, v2_urls = set(), set()
    if v2_corpus_p.exists():
        for d in (json.loads(l) for l in v2_corpus_p.read_text("utf-8").splitlines() if l.strip()):
            v2_ids.add(d["doc_id"])
            v2_urls.add(_nu(d.get("source_url")))

    rows, missing = [], []
    for pid, it in items.items():
        of = root / pid / "output.md"
        if not of.exists():
            missing.append(pid)
            continue
        out = of.read_text("utf-8").strip()
        s = scored.get(pid)
        if s is None:
            missing.append(pid)
            continue
        reqs = it["expected"].get("required_citations") or []
        gold = it["expected"].get("gold_answer") or ""
        v2 = it.get("required_citations_v2") or []
        doc_ids = [c.get("doc_id") for c in v2]
        # 严格口径：required_citations 上逐条判（与宽松同分母）
        cit_s, hit_s, miss_s = strict_citation(reqs, out)
        cit_l, hit_l = loose_citation(reqs, out)
        # 项目口径（score_s1_eval_v2 的 r_citation：金标正文《》名召回）——参照列
        cit_proj, hit_proj, n_proj = SV.citation_recall(gold, out)
        if doc_ids:
            in_corpus = [bool(d) and d in v2_ids for d in doc_ids]
            # 索引里新增文档已改名 w10-*，用 URL 兜底
            in_corpus = [ok or (_nu(c.get("source_url")) in v2_urls)
                         for ok, c in zip(in_corpus, v2)]
        else:  # v1 回退：按标题串在语料里的出现近似
            in_corpus = [((c.replace("《", "").replace("》", "").split("#")[0] in corpus_titles)
                          or (c.replace("《", "").replace("》", "").split("#")[0] in mat_titles))
                         for c in reqs]
        rows.append({
            "id": pid, "role": it.get("role"), "origin": it.get("origin"),
            "sub_scenario": it["sub_scenario"],
            "has_documents": bool((it["input"].get("documents") or [])),
            "query": it["query"],
            "req_citations": reqs,
            "gold_doc_ids": doc_ids,
            "gold_tier_v2": it.get("gold_tier_v2"),
            "cit_kinds": [kind_of(c) for c in reqs],
            "all_page_title": bool(reqs) and all(kind_of(c) == "page" for c in reqs),
            "file_in_corpus": in_corpus,
            "r_citation": cit_s,
            "r_citation_strict_hits": hit_s,
            "r_citation_strict_misses": miss_s,
            "r_citation_loose": cit_l if cit_l is not None else cit_s,
            "r_citation_loose_hits": hit_l,
            "r_citation_project": cit_proj,
            "r_citation_project_hits": hit_proj,
            "r_fact": s.get("r_fact"), "r_fact_scored": s.get("r_fact_scored"),
            "facts_total": s.get("facts_total"), "facts_missed": s.get("facts_missed"),
            "refusal_is_unanswerable": s.get("refusal_is_unanswerable"),
            "refusal_correct": s.get("refusal_correct"),
            "refusal_shape_ok": s.get("refusal_shape_ok"),
            "refusal_dodge": s.get("refusal_dodge"),
            "refusal_note": s.get("refusal_note"),
            "ghost_citations": s.get("ghost_citations"),
            "r_num_traceable": s.get("r_num_traceable"),
            "out_chars": s.get("out_chars"),
            "run_class": s.get("run_class"),
            "final_source": s.get("final_source"),
            "steps": s.get("steps"),
        })

    ans = [r for r in rows if not r["refusal_is_unanswerable"]]
    unans = [r for r in rows if r["refusal_is_unanswerable"]]

    # 缺口分解（严格口径，用行内已算好的 misses）
    gap = Counter()
    gap_items = []
    for r in rows:
        if r["refusal_is_unanswerable"] or not r["req_citations"]:
            continue
        if (r["r_citation"] or 0) >= 1.0:
            continue
        kinds = r["cit_kinds"]
        in_c = r["file_in_corpus"]
        has_docids = bool(r.get("gold_doc_ids"))
        misses = r.get("r_citation_strict_misses") or []
        for c, k, ic in zip(r["req_citations"], kinds, in_c):
            if c not in misses:
                continue
            if has_docids:
                gap["data_side:doc_not_in_corpus_v2" if not ic
                    else "model_side:doc_in_index_but_missed"] += 1
            elif k == "page":
                gap["data_side:gold_is_page_title"] += 1
            elif not ic:
                gap["data_side:file_not_in_corpus"] += 1
            else:
                gap["model_side:file_in_corpus_but_missed"] += 1
        bad_pair = [(c, k, ic) for c, k, ic in zip(r["req_citations"], kinds, in_c)
                    if c in misses and ((ic if has_docids else (k == "file" and ic)))]
        if bad_pair:
            gap["model_side_items"] += 1
        gap_items.append({"id": r["id"], "role": r["role"], "sub_scenario": r["sub_scenario"],
                          "req": r["req_citations"], "kinds": kinds, "in_corpus": in_c,
                          "strict": r["r_citation"], "loose": r["r_citation_loose"],
                          "project": r["r_citation_project"], "missed": misses})

    def slice_by(key):
        d = defaultdict(list)
        for r in rows:
            if r["refusal_is_unanswerable"]:
                continue
            d[str(r[key])].append(r)
        return {k: {"n": len(v),
                    "cit_strict_mean": mean([x["r_citation"] for x in v]),
                    "cit_strict_full": rate([x["r_citation"] for x in v], lambda z: z >= 1.0)[2],
                    "cit_loose_mean": mean([x["r_citation_loose"] for x in v]),
                    "faith_loose_mean": mean([x["r_fact"] for x in v])}
                for k, v in sorted(d.items())}

    ref_ok = sum(1 for r in unans if r["refusal_correct"])
    strict_full_n = sum(1 for r in ans if (r["r_citation"] or 0) >= 1.0)
    strict_full_rate = round(strict_full_n / len(ans), 4) if ans else None
    verdict = ("达标" if strict_full_rate and strict_full_rate >= 0.95
               else "不达标 → S1 降级为『不编造+拒答』弱口径")
    summary = {
        "generated_at": "2026-11-30",
        "items_file": a.items, "runs_root": str(root), "scored_file": a.scored,
        "n_items": len(items), "n_scored": len(rows), "n_missing": len(missing),
        "missing_ids": missing,
        "n_answerable": len(ans), "n_unanswerable": len(unans),
        "primary": {
            "metric": "r_citation（严格，条目级全中率）",
            "denominator": len(ans),
            "numerator": strict_full_n,
            "value": strict_full_rate,
            "threshold": 0.95,
            "verdict": verdict,
            "distance_to_threshold": None if strict_full_rate is None else
            round(0.95 - strict_full_rate, 4),
            "items_needed_to_pass": None if strict_full_rate is None else
            max(0, int(0.95 * len(ans) + 0.999) - strict_full_n),
        },
        "all_100": block(rows),
        "answerable_95": block(ans),
        "existing_73": block([r for r in rows if r["role"] == "existing"]),
        "proposed_27": block([r for r in rows if r["role"] == "proposed"]),
        "by_sub_scenario": slice_by("sub_scenario"),
        "by_origin": slice_by("origin"),
        "by_has_documents": slice_by("has_documents"),
        "by_citation_kind": {
            "all_page_title": block([r for r in ans if r["all_page_title"]]),
            "has_file_citation": block([r for r in ans if not r["all_page_title"]]),
        },
        # 关键条件切片：金标文件是否真在语料里 —— 用来估「数据修好后模型能到多少」
        "by_corpus_coverage": {
            "file_in_corpus": block([r for r in ans if any(r["file_in_corpus"])]),
            "file_not_in_corpus": block([r for r in ans if not any(r["file_in_corpus"])]),
        },
        # v2 金标分层（rebuilt 53 / needs_corpus_add 47）
        "by_gold_tier": {
            str(t): block([r for r in ans if r.get("gold_tier_v2") == t]) if t else {}
            for t in sorted({r.get("gold_tier_v2") for r in rows if r.get("gold_tier_v2")})
        },
        "refusal": {
            "n": len(unans),
            "correct": ref_ok,
            "rate": round(ref_ok / len(unans), 4) if unans else None,
            "verdict": "成立" if unans and ref_ok / len(unans) >= 0.8 else "不成立",
            "rows": [{"id": r["id"], "correct": r["refusal_correct"],
                      "shape_ok": r["refusal_shape_ok"], "dodge": r["refusal_dodge"],
                      "note": r["refusal_note"]} for r in unans],
            "false_refusal_answerable": sum(1 for r in ans if r["refusal_dodge"]),
            "false_refusal_rate": (round(sum(1 for r in ans if r["refusal_dodge"]) / len(ans), 4)
                                   if ans else None),
        },
        "gap_decomposition": dict(gap),
        "gap_items": gap_items,
    }
    (od / "results.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    (od / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1),
                                     encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("gap_items",)},
                     ensure_ascii=False, indent=1))
    return 0


def _out_text(root: Path, pid: str) -> str:
    return (root / pid / "output.md").read_text("utf-8") if (root / pid / "output.md").exists() else ""


if __name__ == "__main__":
    raise SystemExit(main())
