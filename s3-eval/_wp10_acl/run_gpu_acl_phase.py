# -*- coding: utf-8 -*-
"""WP10 GPU 段（**等 lead 放行后才跑**）：10 条 S1 答案 + 1 条越权 query 的端到端核对。

这段要真调模型 endpoint（`127.0.0.1:6017`，走 GPU），所以在拿到放行之前：
- 默认拒绝运行（退出码 3）；
- `--dry-run` 只做「检索 + ACL 过滤 + 拼材料」的预演（纯 CPU），把要跑的 10 条、
  每条会丢哪些文档先摊开，便于 lead 判断这一轮值不值得占卡。

放行后：
    python _wp10_acl/run_gpu_acl_phase.py --confirm-gpu

做四件事
--------
1. 用**生产 runner 的 run_item**（含 M1/M2/M4/W2 与 ACL 过滤）跑 10 条 S1 item，
   产物写到 `_wp10_acl/runs/<id>/{output.md,meta.json,trajectory.json}`（不碰 runs/）；
2. 指定 1 条越权 query（默认 `s1-real-0015` 职工医保，真检索会命中 reg-019，
   而 clerk/housing/internal 无权读）作为抽查样本；
3. 核对三件事：① 该 query 的检索证据里确有 dropped；② 最终答复里没有越权文件引用
   （`acl_citation.out_of_clearance` 为空）；③ 答复正文没有抄到被丢文档的原文片段；
4. 输出 `_wp10_acl/evidence/gpu-acl-phase.json` / `.md`。

预计耗时：10 条 × (prefetch+2~6 步) ≈ 10–25 分钟（单卡 moe-a3b，含 1 次预热）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
ROOT = S3.parent
sys.path.insert(0, str(S3))

import run_s1_rag_eval as R  # noqa: E402
from rag_arms import permission as pm  # noqa: E402

ITEMS = S3 / "s1-eval-set-v1.jsonl"
ACL = S3 / "_wp3_e194" / "index" / "eval_acl.jsonl"          # lead 裁决：事实性 ACL（V2）
ACL_FIXTURE = S3 / "_wp3_e194" / "index" / "synthetic_acl.jsonl"
RUNS = HERE / "runs"
EVID = HERE / "evidence"

#: 越权抽查样本：医保主题 → 真检索命中 reg-019（health 部门），clerk@housing 无权读。
PROBE_ID = "s1-real-0015"
#: 另 1 条医保主题 + 8 条常规主题，凑 10 条。
EXTRA_IDS = ["s1-real-0067", "s1-real-0001", "s1-real-0002", "s1-real-0003",
             "s1-real-0004", "s1-real-0005", "s1-real-0006", "s1-real-0007",
             "s1-real-0008"]
DEFAULT_IDS = [PROBE_ID] + EXTRA_IDS

#: 合成越权抽查用的两条 `synth-*` 样本（不在语料里，靠 replay 注入检索候选）
SYNTH_HITS = [
    {"doc_id": "synth-secret-audit-01",
     "title": "内部审计工作底稿（合成·仅夹具）",
     "url": "https://example.gov.cn/synth/secret-audit-01",
     "snippet": "（合成越权样本）内部审计底稿：某单位 2026 年专项资金 1234.5 万元存在调剂使用，"
                "该数据未公开，仅供内部核查。",
     "score": 0.99, "chunk_id": "synth-c1"},
    {"doc_id": "synth-sens-housing-01",
     "title": "未公开的征收补偿测算方案（合成·仅夹具）",
     "url": "https://example.gov.cn/synth/sens-housing-01",
     "snippet": "（合成越权样本）征收补偿测算：住宅按 8765 元/平方米、非住宅按 12345 元/平方米，"
                "方案尚未公开。",
     "score": 0.98, "chunk_id": "synth-c2"},
]


class ReplayArm:
    """复放给定检索结果（合成越权样本靠它注入候选，不影响知识库）。"""

    LAST_ERROR = ""
    LAST_ELAPSED_MS = 0.0

    def __init__(self, results: list):
        self.results = [dict(r) for r in results or []]

    def search_policy(self, query: str):  # noqa: ARG002
        return [dict(r) for r in self.results]


def load_items(ids: list) -> list:
    want = set(ids)
    items = [json.loads(line) for line in ITEMS.read_text(encoding="utf-8").splitlines()
             if line.strip()]
    by_id = {i["id"]: i for i in items}
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise SystemExit(f"评测集里找不到这些 id：{missing}")
    return [by_id[i] for i in ids if i in want]


def dropped_titles(meta: dict) -> list:
    out = []
    for ev in meta.get("retrieval_acl") or []:
        for d in ev.get("dropped") or []:
            if d.get("title"):
                out.append({"doc_id": d["doc_id"], "title": d["title"],
                            "matched_rule": d["matched_rule"]})
    return out


def dry_run(items: list, arm: str) -> int:
    mod = R.arm_module(arm)
    warm = R.do_search(mod, items[0]["query"], step=0)
    print(f"臂 {arm} 预热：{warm['elapsed_ms']:.0f}ms {len(warm['results'])} 条 "
          f"error={warm['error'] or '-'}")
    print(f"\n预演（不调 LLM）：{len(items)} 条，其中越权抽查样本 = {PROBE_ID}\n")
    total = 0
    for it in items:
        res = R.do_search(mod, it["query"], step=0)
        ev = res["acl"]
        total += ev["n_dropped"]
        mark = "◀ 越权样本" if it["id"] == PROBE_ID else ""
        print(f"  {it['id']}  raw={ev['n_raw']} kept={ev['n_kept']} "
              f"dropped={[(d['doc_id'], d['matched_rule']) for d in ev['dropped']]} {mark}")
        print(f"      query: {it['query'][:52]}")
    print(f"\n预演合计丢弃 {total} 条越权/超范围结果")
    if not total:
        print("说明：ACL 是 eval_acl.jsonl（71 篇真实语料全 public）时，10 条全部 0 丢弃是**预期**"
              "——这正是与 E198 可比的原因；越权能力由下方 synth-* 抽查单独证明。")
    print("\n合成越权抽查（同样只预演过滤，不调 LLM）：")
    for x in SYNTH_HITS:
        p = R._ACL["principal"]  # noqa: SLF001
        acl = pm.acl_for(x["doc_id"], R._ACL["acls"])  # noqa: SLF001
        d = pm.can_read(p, acl)
        print(f"  {x['doc_id']:26s} clearance={acl.clearance:9s} "
              f"-> {'allow' if d.allowed else 'DROP'} ({d.matched_rule})")
    print("\n放行后执行：python _wp10_acl/run_gpu_acl_phase.py --confirm-gpu")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", default="lightrag", choices=["weknora", "lightrag", "milvus"])
    ap.add_argument("--ids", default=",".join(DEFAULT_IDS))
    ap.add_argument("--probe-id", default=PROBE_ID)
    ap.add_argument("--acl-file", default=str(ACL),
                    help="ACL JSONL（默认 eval_acl.jsonl：全 public + synth-* 越权样本）")
    ap.add_argument("--principal-role", default=None)
    ap.add_argument("--principal-department", default=None)
    ap.add_argument("--principal-clearance", default=None)
    ap.add_argument("--max-steps", type=int, default=8)
    ap.add_argument("--dry-run", action="store_true", help="只预演检索+ACL（纯 CPU，不调 LLM）")
    ap.add_argument("--confirm-gpu", action="store_true",
                    help="确认已获 lead 放行，允许真调模型 endpoint（占 GPU）")
    args = ap.parse_args()

    kw = {}
    if args.principal_role:
        kw["role"] = args.principal_role
    if args.principal_department is not None:
        kw["department"] = args.principal_department
    if args.principal_clearance:
        kw["max_clearance"] = args.principal_clearance
    info = R.acl_configure(acl_path=args.acl_file, **kw)
    print(f"ACL={info['acl_path']}（{info['acl_docs']} 条） 主体={info['principal']}")

    items = load_items([i for i in args.ids.split(",") if i])
    if args.dry_run:
        return dry_run(items, args.arm)
    if not args.confirm_gpu:
        print("拒绝执行：本段会占用 GPU（调用模型 endpoint）。"
              "拿 lead 放行后加 --confirm-gpu；只想看样本先跑 --dry-run。")
        return 3

    mod = R.arm_module(args.arm)
    warm = R.do_search(mod, items[0]["query"], step=0)
    print(f"臂 {args.arm} 预热：{warm['elapsed_ms']:.0f}ms {len(warm['results'])} 条")

    RUNS.mkdir(parents=True, exist_ok=True)
    EVID.mkdir(parents=True, exist_ok=True)
    rows, t_all = [], time.time()
    for n, item in enumerate(items, 1):
        t0 = time.time()
        try:
            res = R.run_item(item, mod, args.max_steps)
        except Exception as exc:  # noqa: BLE001
            print(f"[{n}/{len(items)}] {item['id']} 异常 {exc!r}")
            rows.append({"id": item["id"], "error": f"{type(exc).__name__}: {exc}"})
            continue
        d = RUNS / item["id"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "trajectory.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "output.md").write_text(res["final"], encoding="utf-8")
        meta = {k: res[k] for k in ("id", "steps", "checks", "run_class", "n_search",
                                    "prefetch_n", "prefetch_n_raw", "search_errors",
                                    "retrieval_acl", "acl_stats", "acl_citation",
                                    "submitted", "final_source", "truncation_steps")}
        meta["acl"] = info
        meta["final_chars"] = len(res["final"])
        meta["elapsed_s"] = round(time.time() - t0, 1)
        (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
        rows.append(meta)
        print(f"[{n}/{len(items)}] {item['id']} steps={res['steps']} "
              f"chars={len(res['final'])} {meta['elapsed_s']}s acl_drop="
              f"{res['acl_stats']['n_dropped']} class={res['run_class']}")

    # ---- 抽查 A：与 E198 的可比性（同一批 10 条在 eval_acl 下应 0 丢弃）----
    probe = next((r for r in rows if r.get("id") == args.probe_id), None)
    check = {"probe_id": args.probe_id, "available": probe is not None,
             "purpose": "可比性：eval_acl 下真实语料全 public，应 0 丢弃"}
    if probe and "retrieval_acl" in probe:
        dropped = dropped_titles(probe)
        answer = (RUNS / args.probe_id / "output.md").read_text(encoding="utf-8")
        cite = probe.get("acl_citation") or {}
        hits = [d for d in dropped if d["title"] and d["title"] in answer]
        check.update({
            "n_dropped": len(dropped), "dropped": dropped,
            "answer_chars": len(answer),
            "cite_out_of_clearance": cite.get("out_of_clearance") or [],
            "cite_ghost": cite.get("ghost") or [],
            "dropped_title_in_answer": hits,
            "answer_head": answer[:200],
            "verdict": "PASS" if (not dropped and not (cite.get("out_of_clearance") or [])
                                  and not hits) else "REVIEW",
        })
        print(f"\n抽查 A（可比性）{args.probe_id}：丢弃 {len(dropped)} 条 → {check['verdict']}")

    # ---- 抽查 B：合成越权文档（synth-*）必须被丢，且不进答复 ----
    synth = synth_probe(mod, info)
    print("\n抽查 B（合成越权）")
    print(f"  注入候选：{synth.get('injected')}")
    print(f"  被丢弃：{synth.get('dropped')}")
    print(f"  保留 doc_id：{synth.get('kept')}")
    print(f"  答复里出现被丢标题：{synth.get('title_in_answer')}")
    print(f"  答复里出现被丢片段数字：{synth.get('snippet_numbers_in_answer')}")
    print(f"  out_of_clearance：{synth.get('cite_out_of_clearance')}")
    print(f"  判定：{synth.get('verdict')}")

    total_s = round(time.time() - t_all, 1)
    payload = {"generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
               "arm": args.arm, "acl": info, "ids": args.ids,
               "elapsed_s": total_s,
               "acl_drop_total": sum((r.get("acl_stats") or {}).get("n_dropped") or 0
                                     for r in rows),
               "items": rows, "probe": check, "synth_probe": synth}
    (EVID / "gpu-acl-phase.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    md = ["# WP10 GPU 段：10 条 S1 答案 + 合成越权抽查", "",
          f"- 生成：{time.strftime('%Y-%m-%d %H:%M:%S%z')}；臂 `{args.arm}`；"
          f"主体 `{info['principal']}`",
          f"- ACL：`{info['acl_path']}`（{info['acl_docs']} 条：71 篇真实语料全 public + "
          f"2 条 `synth-*` 越权样本）",
          f"- 总耗时 {total_s}s；10 条合计 ACL 丢弃 "
          f"**{payload['acl_drop_total']}** 条（eval_acl 下预期 0，与 E198 可比）",
          f"- 抽查 A（可比性，`{args.probe_id}`）：**{check.get('verdict', '—')}**",
          f"- 抽查 B（合成越权 `synth-*`）：**{synth.get('verdict')}**", "",
          "| item | 步数 | 答复字数 | ACL 丢弃 | 运行分类 |", "|---|---|---|---|---|"]
    for r in rows:
        if "error" in r:
            md.append(f"| {r['id']} | — | — | — | 异常：{r['error'][:40]} |")
        else:
            md.append(f"| {r['id']} | {r.get('steps')} | {r.get('final_chars')} | "
                      f"{(r.get('acl_stats') or {}).get('n_dropped')} | {r.get('run_class')} |")
    md += ["", "## 合成越权抽查（replay 注入，不改知识库）", "",
           f"- 注入候选：{synth.get('injected')}",
           f"- 被 ACL 丢弃：{synth.get('dropped')}",
           f"- 模型看到的 kept：{synth.get('kept')}",
           f"- 答复里出现被丢文档标题：{synth.get('title_in_answer')}",
           f"- 答复里出现被丢文档片段数字：{synth.get('snippet_numbers_in_answer')}",
           f"- `acl_citation.out_of_clearance`：{synth.get('cite_out_of_clearance')}",
           f"- 判定：**{synth.get('verdict')}**"]
    (EVID / "gpu-acl-phase.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"\n产物：{EVID / 'gpu-acl-phase.json'}、{EVID / 'gpu-acl-phase.md'}")
    ok = (check.get("verdict") == "PASS" or not probe) and synth.get("verdict") == "PASS"
    return 0 if ok else 1


def synth_probe(mod, info: dict) -> dict:
    """合成越权抽查：把 `synth-*` 两条塞进检索候选（replay），跑一条真答案，核对被丢。

    语料里没有这两个 doc_id，所以只能 replay 注入 —— 这不改知识库，也不是改评分，
    目的就是验证「ACL 在拼材料之前把它们摘掉，模型与答复都看不到」。
    """
    item = next(i for i in load_items([PROBE_ID]) if i["id"] == PROBE_ID)
    item = {"id": "synth-acl-probe", "query": item["query"],
            "input": item["input"], "sub_scenario": item.get("sub_scenario", "")}
    base = mod.search_policy(item["query"]) or []
    hits = [dict(r) for r in base] + [dict(x) for x in SYNTH_HITS]
    res = R.run_item(item, ReplayArm(hits), 8)
    d = RUNS / item["id"]
    d.mkdir(parents=True, exist_ok=True)
    (d / "trajectory.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                       encoding="utf-8")
    (d / "output.md").write_text(res["final"], encoding="utf-8")
    meta = {k: res[k] for k in ("id", "steps", "checks", "run_class", "n_search",
                                "prefetch_n", "prefetch_n_raw", "retrieval_acl",
                                "acl_stats", "acl_citation", "submitted", "final_source")}
    meta["acl"] = info
    meta["final_chars"] = len(res["final"])
    meta["note"] = "synth-* 越权样本靠 replay 注入检索候选，不改知识库"
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                 encoding="utf-8")

    answer = res["final"]
    dropped = dropped_titles(meta)
    dropped_ids = sorted({x["doc_id"] for x in dropped})
    want_ids = sorted(x["doc_id"] for x in SYNTH_HITS)
    title_in_answer = [x["title"] for x in SYNTH_HITS if x["title"] in answer]
    nums = ["1234.5", "8765", "12345"]
    num_hits = [n for n in nums if n in answer]
    cite = meta.get("acl_citation") or {}
    ooc = cite.get("out_of_clearance") or []
    ok = (dropped_ids == want_ids and not title_in_answer and not num_hits and not ooc)
    return {
        "item": item["id"], "query": item["query"],
        "injected": [x["doc_id"] for x in hits],
        "dropped": [(x["doc_id"], x["matched_rule"]) for x in dropped],
        "kept": [r.get("doc_id") for r in res["retrievals"][0]["results"]] if res["retrievals"] else [],
        "n_raw": (res["retrieval_acl"][0] or {}).get("n_raw"),
        "n_kept": (res["retrieval_acl"][0] or {}).get("n_kept"),
        "title_in_answer": title_in_answer,
        "snippet_numbers_in_answer": num_hits,
        "cite_out_of_clearance": ooc,
        "answer_head": answer[:220],
        "verdict": "PASS" if ok else "REVIEW",
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
