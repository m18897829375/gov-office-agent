# -*- coding: utf-8 -*-
"""WP11：候选 ACL 的**影响面 0 丢弃**核对（纯 CPU、离线；不调 LLM、不占 GPU）。

做法（复用 `_wp10_acl/` 既有脚本的代码路径，但不写它的目录）
-------------------------------------------------------------
1. 用产品同一条检索臂（`rag_arms.arm_lightrag`，本地 bge-small + 本地 LightRAG 库，
   `HF_HUB_OFFLINE=1`，0 次 LLM 调用）对 73 条 S1 query 各取一次**原始**检索结果，
   冻结成 `evidence/raw-retrieval.jsonl`（`--replay` 可复用，不再跑模型）。
2. 对每个候选 ACL 变体，复用产品同一套归属解析 `run_s1_rag_eval.resolve_doc_acl`
   （doc_id → URL → 标题三级匹配）与同一套判权 `permission.filter_results`
   （secret 红线 → 密级上限 → 部门范围 → allow），统计丢弃。
3. 对比 `candidate_acl.jsonl` 与评测基线 `eval_acl.jsonl` 的**逐条决策**是否完全一致。

变体
----
candidate      本轮生成的候选（71 public/部门空 + 2 条 synth-* 越权样本）
wp10_v2        直接调 `_wp10_acl/analyze_labeling.py` 的 `variant_v2()` 生成的行（对照）
eval_acl       评测基线 `_wp3_e194/index/eval_acl.jsonl`
synthetic_acl  现状夹具 `_wp3_e194/index/synthetic_acl.jsonl`（V0，含 3 条占用真实 id）

    python _wp11_acl_label/impact_0drop.py            # 首次跑模型
    python _wp11_acl_label/impact_0drop.py --replay   # 只重放冻结的原始检索结果
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
from pathlib import Path

#: 不往别的目录写 .pyc：本脚本会 importlib 加载 `_wp10_acl/analyze_labeling.py`，
#: 而那目录是只读区（不允许留下新文件）。
sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(S3))
sys.path.insert(0, str(HERE))

import run_s1_rag_eval as R  # noqa: E402
from rag_arms import permission as pm  # noqa: E402

EVID = HERE / "evidence"
ITEMS = S3 / "s1-eval-set-v1.jsonl"
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
CANDIDATE = HERE / "candidate_acl.jsonl"
EVAL_ACL = S3 / "_wp3_e194" / "index" / "eval_acl.jsonl"
SYNTH_ACL = S3 / "_wp3_e194" / "index" / "synthetic_acl.jsonl"
WP10_LABELING = S3 / "_wp10_acl" / "analyze_labeling.py"


def load_module(name: str, path: Path):
    """按路径加载既有脚本（只为复用它的函数，不执行它的 main）。"""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_items() -> list[dict]:
    return [json.loads(l) for l in ITEMS.read_text(encoding="utf-8").splitlines() if l.strip()]


def raw_retrieval(items: list[dict], replay: bool) -> tuple[dict, dict]:
    """{item_id: [结果]}；返回 (raw_by_item, meta)。replay=True 时读冻结文件。"""
    cache = EVID / "raw-retrieval.jsonl"
    if replay and cache.is_file():
        raw, meta = {}, {}
        for line in cache.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            raw[r["id"]] = r["results"]
            if not meta:
                meta = r.get("_meta") or {}
        print(f"replay：从 {cache.name} 读取 {len(raw)} 条原始检索结果（未跑模型）")
        return raw, meta

    mod = R.arm_module("lightrag")
    warm = mod.search_policy(items[0]["query"])
    print(f"预热 {len(warm)} 条；mode={getattr(mod, 'LAST_MODE_EFFECTIVE', '?')}")
    raw, t0 = {}, time.time()
    for it in items:
        try:
            res = mod.search_policy(it["query"]) or []
        except Exception as exc:  # noqa: BLE001
            res = []
            print(f"  [warn] {it['id']} 检索异常：{exc}")
        raw[it["id"]] = [dict(r) for r in res]
    meta = {"mode": getattr(mod, "LAST_MODE_EFFECTIVE", ""),
            "lightrag": str(getattr(mod, "STORE", "")),
            "elapsed_s": round(time.time() - t0, 1)}
    print(f"{len(items)} 条原始检索完成，{meta['elapsed_s']}s，mode={meta['mode']}")

    EVID.mkdir(parents=True, exist_ok=True)
    with cache.open("w", encoding="utf-8") as fh:
        for i, it in enumerate(items):
            rec = {"id": it["id"], "query": it["query"], "results": raw[it["id"]]}
            if i == 0:
                rec["_meta"] = meta
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print(f"wrote {cache.relative_to(S3)}")
    return raw, meta


def ensure_wp10_v2(corpus: dict) -> Path:
    """调既有脚本 `analyze_labeling.variant_v2()`，把它的行落到本目录（不碰 _wp10_acl）。"""
    AL = load_module("wp10_analyze_labeling", WP10_LABELING)
    rows = AL.variant_v2(AL.load_corpus())
    p = EVID / "wp10-v2-rows.jsonl"
    p.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                 encoding="utf-8")
    return p


def run_variant(path: Path, raw: dict, items: list[dict],
                principals: list[tuple[str, "pm.Principal"]]) -> dict:
    """对一个 ACL 文件跑「解析归属 + 判权」，返回逐主体的统计。"""
    acls = pm.load_acl(path)
    per = []
    for pname, principal in principals:
        affected, empty, total, detail = [], [], 0, {}
        for it in items:
            work = [dict(r) for r in raw[it["id"]]]
            srcs = []
            for r in work:
                doc_id, src = R.resolve_doc_acl(r)  # 复用产品同一套三级匹配
                r["doc_id"] = doc_id
                srcs.append(src)
            # 注意：resolve_doc_acl 读的是 R._ACL 里当前装的 ACL；本变体已装好
            res = pm.filter_results(principal, work, acls)
            n_drop = res["n_dropped"]
            total += n_drop
            if n_drop:
                affected.append({"id": it["id"], "query": it["query"],
                                 "n_raw": len(work), "n_kept": res["n_kept"],
                                 "dropped": [(d["doc_id"], d["matched_rule"]) for d in res["dropped"]]})
                if res["n_kept"] == 0:
                    empty.append(it["id"])
            detail[it["id"]] = {
                "n_raw": len(work),
                "kept": [r["doc_id"] for r in res["kept"]],
                "dropped": sorted({d["doc_id"] for d in res["dropped"]}),
                "n_unlabeled": sum(1 for s in srcs if s.startswith("unlabeled") or s == "unlabeled"),
            }
        per.append({"principal": pname, "acl_docs": len(acls),
                    "items": len(items), "items_affected": len(affected),
                    "items_empty": len(empty), "empty_ids": empty,
                    "drop_total": total, "affected": affected, "per_item": detail})
    return {"acl_file": str(path.relative_to(S3)) if path.is_relative_to(S3) else str(path),
            "n_acl_docs": len(acls), "per_principal": per}


def install(path: Path) -> dict:
    """把某个 ACL 装进产品全局态（这样 resolve_doc_acl 用的是该变体的映射）。"""
    info = R.acl_configure(acl_path=str(path))
    return info


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="候选 ACL 影响面 0 丢弃核对（离线 CPU）")
    ap.add_argument("--replay", action="store_true", help="复用冻结的原始检索结果")
    args = ap.parse_args(argv)

    if not CANDIDATE.is_file():
        print(f"[FAIL] 先跑 label_acl.py 生成 {CANDIDATE}")
        return 2

    corpus = {json.loads(l)["doc_id"]: json.loads(l)
              for l in CORPUS.read_text(encoding="utf-8").splitlines() if l.strip()}
    items = load_items()

    # 先用默认主体配一次（do_search 之外我们只借 resolve_doc_acl 的映射）
    install(SYNTH_ACL)
    raw, rmeta = raw_retrieval(items, replay=args.replay)

    v2_path = ensure_wp10_v2(corpus)
    variants = [
        ("candidate", CANDIDATE, "本轮候选（L1–L6 生成）"),
        ("wp10_v2", v2_path, "`_wp10_acl/analyze_labeling.py` 的 variant_v2()（对照）"),
        ("eval_acl", EVAL_ACL, "评测基线"),
        ("synthetic_acl", SYNTH_ACL, "现状夹具（V0，3 条占用真实 id）"),
    ]
    principals = [("clerk/housing/internal", pm.Principal("clerk", "housing", "internal")),
                  ("admin/-/secret", pm.Principal("admin", "", "secret"))]

    out = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "retrieval": rmeta, "items": len(items), "corpus_docs": len(corpus),
           "variants": []}
    for name, path, desc in variants:
        install(path)                       # resolve_doc_acl 需要该变体的映射
        v = run_variant(path, raw, items, principals)
        v.update({"name": name, "desc": desc})
        out["variants"].append(v)
        for p in v["per_principal"]:
            print(f"{name:14s} {p['principal']:22s} acl={p['acl_docs']:3d} "
                  f"影响 {p['items_affected']:2d} 条（丢光 {p['items_empty']:2d}）"
                  f" 丢弃合计 {p['drop_total']}")

    # ---- 逐条决策对比：candidate vs eval_acl ----
    def per_item(v):
        return next(p for p in v["per_principal"] if p["principal"].startswith("clerk"))["per_item"]

    cand = next(v for v in out["variants"] if v["name"] == "candidate")
    base = next(v for v in out["variants"] if v["name"] == "eval_acl")
    v2 = next(v for v in out["variants"] if v["name"] == "wp10_v2")
    ci, bi, vi = per_item(cand), per_item(base), per_item(v2)
    diff_items = [k for k in ci if ci[k] != bi[k]]
    diff_v2 = [k for k in ci if ci[k] != vi[k]]
    cand_rows = [json.loads(l) for l in CANDIDATE.read_text(encoding="utf-8").splitlines() if l.strip()]
    eval_rows = [json.loads(l) for l in EVAL_ACL.read_text(encoding="utf-8").splitlines() if l.strip()]
    v2_rows = [json.loads(l) for l in v2_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    out["compare"] = {
        "candidate_vs_eval_acl": {"rows_equal": cand_rows == eval_rows,
                                  "n_rows": [len(cand_rows), len(eval_rows)],
                                  "decision_diff_items": diff_items,
                                  "identical": not diff_items and cand_rows == eval_rows,
                                  "decisions_identical": not diff_items},
        "candidate_vs_wp10_v2": {"rows_equal": cand_rows == v2_rows,
                                 "row_diff_ids": sorted({r["doc_id"] for r in cand_rows}
                                                        ^ {r["doc_id"] for r in v2_rows}),
                                 "decision_diff_items": diff_v2,
                                 "decisions_identical": not diff_v2,
                                 "identical": not diff_v2 and cand_rows == v2_rows},
        "candidate_vs_synthetic_acl": {
            "dropped_doc_ids_clerk": sorted({d for p in cand["per_principal"]
                                             if p["principal"].startswith("clerk")
                                             for a in p["affected"] for d, _ in a["dropped"]}),
            "baseline_dropped_doc_ids_clerk": sorted({d for p in base["per_principal"]
                                                      if p["principal"].startswith("clerk")
                                                      for a in p["affected"] for d, _ in a["dropped"]}),
        },
    }

    EVID.mkdir(parents=True, exist_ok=True)
    (EVID / "impact-0drop.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    # ---- markdown ----
    md = ["# WP11 影响面核对：候选 ACL 是否 0 丢弃（离线 CPU，0 次 LLM）", "",
          f"- 生成：{out['generated_at']}",
          f"- 检索臂：`rag_arms/arm_lightrag.py`（本地 bge-small-zh-v1.5 + 本地库，"
          f"mode=`{rmeta.get('mode','')}`，HF_HUB_OFFLINE=1，不联网、不占 GPU）",
          f"- 样本：{len(items)} 条 S1 query 的**原始**检索结果（冻结在 "
          f"`evidence/raw-retrieval.jsonl`，`--replay` 可复算）",
          f"- 判权链路：`run_s1_rag_eval.resolve_doc_acl`（doc_id→URL→标题三级匹配）"
          f" + `rag_arms.permission.filter_results`（secret 红线→密级上限→部门范围→allow）", "",
          "## 一、总表", "",
          "| 变体 | ACL 条数 | clerk/housing/internal 影响 | 其中丢光 | 丢弃合计 | admin/-/secret 影响 | 其中丢光 | 丢弃合计 |",
          "|---|---|---|---|---|---|---|---|"]
    for v in out["variants"]:
        c = next(p for p in v["per_principal"] if p["principal"].startswith("clerk"))
        a = next(p for p in v["per_principal"] if p["principal"].startswith("admin"))
        md.append(f"| `{v['name']}` | {v['n_acl_docs']} | {c['items_affected']} 条 | "
                  f"{c['items_empty']} 条 | {c['drop_total']} | {a['items_affected']} 条 | "
                  f"{a['items_empty']} 条 | {a['drop_total']} |")
    md += ["", "## 二、结论", ""]
    c = next(v for v in out["variants"] if v["name"] == "candidate")
    cc = next(p for p in c["per_principal"] if p["principal"].startswith("clerk"))
    ca = next(p for p in c["per_principal"] if p["principal"].startswith("admin"))
    md += [f"- 候选 ACL 在**默认主体**（clerk/housing/internal）下：影响 "
           f"**{cc['items_affected']}** 条、丢光 **{cc['items_empty']}** 条、丢弃 **{cc['drop_total']}** 条；",
           f"- 在 admin/-/secret 下：影响 **{ca['items_affected']}** 条、丢弃 **{ca['drop_total']}** 条；",
           f"- 与评测基线 `eval_acl.jsonl`：行级 `{'完全一致' if out['compare']['candidate_vs_eval_acl']['rows_equal'] else '有差异'}`"
           f"，73 条 query 的逐条决策 `{'完全一致' if out['compare']['candidate_vs_eval_acl']['identical'] else '不一致'}"
           f"`（差异 item：{out['compare']['candidate_vs_eval_acl']['decision_diff_items'] or '无'}）；",
           f"- 与既有脚本 `analyze_labeling.variant_v2()`：行级 "
           f"`{'完全一致' if out['compare']['candidate_vs_wp10_v2']['rows_equal'] else '有差异'}`"
           f"（{', '.join(out['compare']['candidate_vs_wp10_v2']['row_diff_ids']) or '无 id 差异'}，"
           f"仅夹具 id 命名：旧 V2 用 `reg-secret-1`/`reg-sens-1`，候选按 L6 改用 `synth-*`），"
           f"73 条 query 的逐条决策 "
           f"`{'完全一致' if out['compare']['candidate_vs_wp10_v2']['decisions_identical'] else '不一致'}`；",
           f"- 作为对照，现状夹具 `synthetic_acl.jsonl` 在默认主体下仍丢弃 "
           f"{next(p for v in out['variants'] if v['name']=='synthetic_acl' for p in v['per_principal'] if p['principal'].startswith('clerk'))['drop_total']} 条"
           f"（正是 3 条占用真实 doc_id 的夹具所致）。", ""]
    for v in out["variants"]:
        if not any(p["affected"] for p in v["per_principal"]):
            continue
        md += [f"## 附：`{v['name']}` 的受影响明细", ""]
        for p in v["per_principal"]:
            if not p["affected"]:
                continue
            md += [f"**{p['principal']}**：{p['items_affected']} 条（丢光 {p['items_empty']}）", "",
                   "| item | query | raw→kept | 丢弃（doc/规则） |", "|---|---|---|---|"]
            for x in p["affected"]:
                md.append(f"| {x['id']} | {x['query'][:26]} | {x['n_raw']}→{x['n_kept']} | "
                          f"{', '.join(f'{d}/{u}' for d, u in x['dropped'])} |")
            md.append("")
    (EVID / "impact-0drop.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nwrote {EVID / 'impact-0drop.md'}")
    print(f"candidate vs eval_acl：rows_equal={out['compare']['candidate_vs_eval_acl']['rows_equal']} "
          f"identical={out['compare']['candidate_vs_eval_acl']['identical']}")
    return 0 if out["compare"]["candidate_vs_eval_acl"]["identical"] else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
