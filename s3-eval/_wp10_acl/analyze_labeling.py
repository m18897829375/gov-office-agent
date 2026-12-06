# -*- coding: utf-8 -*-
"""WP10 待决事项 #2 的证据：候选打标语料规则的**影响面**（纯 CPU，不调 LLM）。

对 4 套候选 ACL 各跑一遍「73 条 S1 query 的预取 + 过滤」，看两类主体下会丢多少：
  - `clerk / housing / internal`（现有评测口径 = 现行默认主体）
  - `admin / — / secret`（lead 倾向的评测基线主体，与 E198 可比）

变体
----
V0  现状：`_wp3_e194/index/synthetic_acl.jsonl`（5 条合成标注，其中 3 条的 doc_id
    落在真实语料里：qa-001 / reg-003 / reg-019）。
V1  「全量打标 + 挂部门」：71 篇全部 public，部门按标题主题猜（演示用分类器）。
    —— 用来量化「公开页面也挂部门」的代价。
V2  「全量打标 + 部门留空」（推荐）：71 篇全部 public、department 空；
    另保留 2 条纯合成越权样本（reg-sens-1 / reg-secret-1，语料里不存在）。
V3  「只修夹具」：V0 去掉对真实 doc_id 的 3 条覆盖，只留 2 条纯合成越权样本。
    —— 最小改动：夹具不再篡改真实文档的密级。

    python _wp10_acl/analyze_labeling.py

产物：`evidence/labeling-impact.json` / `.md`、`candidate_acl/*.jsonl`
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
sys.path.insert(0, str(S3))

import run_s1_rag_eval as R  # noqa: E402
from rag_arms import permission as pm  # noqa: E402

EVID = HERE / "evidence"
CAND = HERE / "candidate_acl"
ITEMS = S3 / "s1-eval-set-v1.jsonl"
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"

#: 演示用「主题 -> 归口部门」分类器（只为估算影响面，不是生产规则）。
#: 生产上应由入库元数据（发文部门/栏目）给，不该靠标题猜。
TOPIC_DEPT: list[tuple[str, str]] = [
    (r"医保|医疗保险|生育保险|医疗|门诊|住院|药品", "health"),
    (r"养老保险|退休|社保|社会保险|就业|培训补贴|工伤|失业保险|劳动", "hrss"),
    (r"公积金|维修资金|住房|电梯|小区|物业|保障房|租赁", "housing"),
    (r"户口|居住证|身份证|驾照|交通|驾驶证|出入境|护照", "police"),
    (r"婚姻|离婚|低保|高龄|残疾|救助|殡葬|收养", "civil"),
    (r"入学|教育|学校|高考|幼儿园|教师", "education"),
    (r"税|发票|纳税|个体工商户", "tax"),
    (r"不动产|宅基地|自建房|土地|登记|规划", "natural_resources"),
    (r"灾害|应急|消防|安全事故|防汛", "emergency"),
    (r"环境|污染|生态|排污", "ecology"),
]


def topic_dept(title: str) -> str:
    for pat, dept in TOPIC_DEPT:
        if re.search(pat, title or ""):
            return dept
    return ""


def load_corpus() -> dict:
    return {json.loads(l)["doc_id"]: json.loads(l)
            for l in CORPUS.read_text(encoding="utf-8").splitlines() if l.strip()}


def synth_rows() -> list:
    p = S3 / "_wp3_e194" / "index" / "synthetic_acl.jsonl"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def variant_v0(corpus: dict) -> list:
    return synth_rows()


def variant_v1(corpus: dict) -> list:
    return [{"doc_id": d, "title": c.get("title", ""), "clearance": "public",
             "department": topic_dept(c.get("title", "")),
             "source_url": c.get("source_url", "")} for d, c in corpus.items()]


def variant_v2(corpus: dict) -> list:
    rows = [{"doc_id": d, "title": c.get("title", ""), "clearance": "public",
             "department": "", "source_url": c.get("source_url", "")}
            for d, c in corpus.items()]
    rows += [r for r in synth_rows() if r["doc_id"] not in corpus]
    return rows


def variant_v3(corpus: dict) -> list:
    return [r for r in synth_rows() if r["doc_id"] not in corpus]


VARIANTS = [
    ("V0-现状", "现状：5 条合成标注（3 条覆盖真实 doc_id）", variant_v0),
    ("V1-全量+部门", "71 篇 public + 按标题猜部门（量化「公开页面也挂部门」的代价）", variant_v1),
    ("V2-全量+部门空", "71 篇 public + 部门留空，另留 2 条纯合成越权样本（推荐）", variant_v2),
    ("V3-只修夹具", "夹具只留 2 条纯合成越权样本，不再覆盖真实 doc_id（最小改动）", variant_v3),
]

PRINCIPALS = [
    ("clerk/housing/internal", pm.Principal("clerk", "housing", "internal")),
    ("admin/-/secret", pm.Principal("admin", "", "secret")),
]


def main() -> int:
    R.acl_configure()                       # 只为复用 do_search 的臂加载与过滤链路
    corpus = load_corpus()
    items = [json.loads(l) for l in ITEMS.read_text(encoding="utf-8").splitlines() if l.strip()]

    mod = R.arm_module("lightrag")
    warm = R.do_search(mod, items[0]["query"], step=0)
    print(f"预热 {warm['elapsed_ms']:.0f}ms {len(warm['results'])} 条")

    # 只取一次**未过滤**的原始检索结果（直接打臂，不经 do_search 的 ACL），四套变体复用
    raw_by_item: dict[str, list] = {}
    t0 = time.time()
    for it in items:
        try:
            raw = mod.search_policy(it["query"]) or []
        except Exception:  # noqa: BLE001
            raw = []
        raw_by_item[it["id"]] = [dict(r) for r in raw]
    print(f"73 条原始检索完成，用时 {time.time() - t0:.1f}s")

    out = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
           "corpus_docs": len(corpus), "items": len(items), "variants": []}
    CAND.mkdir(parents=True, exist_ok=True)

    for vid, desc, fn in VARIANTS:
        rows = fn(corpus)
        path = CAND / f"{vid.split('-')[0].lower()}.jsonl"
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
                        encoding="utf-8")
        acls = pm.load_acl(path)
        per_principal = []
        for pname, principal in PRINCIPALS:
            affected, empty, total_drop, detail = [], [], 0, []
            for it in items:
                raw = [dict(r) for r in raw_by_item[it["id"]]]
                # 复用产品同一套归属解析（含 doc_id/URL/标题三级匹配）
                for r in raw:
                    r["doc_id"] = R.resolve_doc_acl(r)[0]
                res = pm.filter_results(principal, raw, acls)
                n_drop = res["n_dropped"]
                total_drop += n_drop
                if n_drop:
                    affected.append({"id": it["id"], "query": it["query"],
                                     "n_raw": len(raw), "n_kept": res["n_kept"],
                                     "dropped": [(d["doc_id"], d["matched_rule"])
                                                 for d in res["dropped"]]})
                    if res["n_kept"] == 0:
                        empty.append(it["id"])
                detail.append(n_drop)
            per_principal.append({"principal": pname, "acl_docs": len(rows),
                                  "items_affected": len(affected),
                                  "items_empty": len(empty), "empty_ids": empty,
                                  "drop_total": total_drop, "affected": affected})
            print(f"{vid:14s} {pname:24s} acl={len(rows):3d} 影响 {len(affected):2d} 条 "
                  f"（丢光 {len(empty):2d}）丢弃合计 {total_drop}")
        out["variants"].append({"id": vid, "desc": desc, "acl_file": str(path.relative_to(HERE)),
                                "n_acl_docs": len(rows), "per_principal": per_principal})

    (EVID / "labeling-impact.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    md = ["# WP10 待决 #2：候选打标规则的影响面（纯 CPU 估算）", "",
          f"- 生成：{time.strftime('%Y-%m-%d %H:%M:%S%z')}",
          f"- 语料 {len(corpus)} 篇（qa_page 45 / regulation 26，全部是已公开发布的政府网页）",
          f"- 样本：73 条 S1 query 的**预取**检索结果，四套 ACL 复用同一批原始结果", "",
          "| 变体 | ACL 条数 | clerk/housing/internal 影响 | 其中丢光 | | admin/-/secret 影响 | 其中丢光 |",
          "|---|---|---|---|---|---|---|"]
    for v in out["variants"]:
        c = next(p for p in v["per_principal"] if p["principal"].startswith("clerk"))
        a = next(p for p in v["per_principal"] if p["principal"].startswith("admin"))
        md.append(f"| {v['id']} | {v['n_acl_docs']} | {c['items_affected']} 条 | "
                  f"{c['items_empty']} 条 | | {a['items_affected']} 条 | {a['items_empty']} 条 |")
    md += ["", "> 「影响」= 该 query 的预取结果里有文档被 ACL 丢掉；「丢光」= 一条都没剩。", ""]
    for v in out["variants"]:
        md += [f"## {v['id']}", "", f"{v['desc']}", ""]
        for p in v["per_principal"]:
            md.append(f"**{p['principal']}**：影响 {p['items_affected']} 条"
                      f"（丢光 {p['items_empty']} 条），丢弃合计 {p['drop_total']} 条")
            if p["affected"]:
                md += ["", "| item | query | raw→kept | 丢弃（doc/规则） |", "|---|---|---|---|"]
                for x in p["affected"]:
                    md.append(f"| {x['id']} | {x['query'][:26]} | {x['n_raw']}→{x['n_kept']} | "
                              f"{', '.join(f'{d}/{u}' for d, u in x['dropped'])} |")
            md.append("")
    (EVID / "labeling-impact.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\nwrote {EVID / 'labeling-impact.md'} 与 {CAND}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
