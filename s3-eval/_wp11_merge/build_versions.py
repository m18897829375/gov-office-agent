# -*- coding: utf-8 -*-
"""把「金标 v2 候选」版本化为可并入 / 可回滚的产物（默认只写 `_wp11_merge/versions/`）。

产出
----
    versions/s1-eval-set-v1.1.jsonl     100 条：base 行**逐字节保留** + 追加 4 个 v2 字段
    versions/s1-rag-gold-v2.jsonl        53 条：rag gold 逐字节保留 + v2 引用视图
    versions/proposed_changes.jsonl      建议变更（5 条不可回答改标 + 2 条条款号修正 + 2 条派生发现）
    versions/citation-diff.jsonl        123 条引用逐条 old→new 归类（影响面明细）
    versions/versions-manifest.json     计数 / 哈希 / gem_version 口径 / 影响面统计
    versions/SHA256SUMS.txt

为什么能保证「原有字段逐字保留」
--------------------------------
v2 候选文件每一行都是 `base 行去掉末尾 '}'` + `, "required_citations_v2": …` 的**字节前缀**关系
（本脚本每次都会重新断言这一点）。因此 v1.1 的每一行由「base 原始字节」+「v2 尾巴字节」拼接而成，
原字段不是"重新序列化后相等"，而是**一个字节都没被碰过**。

用法
----
    python _wp11_merge\\build_versions.py            # 生成（幂等：内容相同则不重写）
    python _wp11_merge\\build_versions.py --force    # 强制重写
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mlib as M  # noqa: E402

HERE = M.HERE
S3 = M.S3
OUTDIR = HERE / "versions"

BASE_SET = S3 / "_wp7_e198" / "eval-100" / "eval-100-set.jsonl"
BASE_MANIFEST = S3 / "_wp7_e198" / "eval-100" / "eval-100-manifest.json"
V2_GOLD = S3 / "_wp10_gold" / "eval-100-set-v2.jsonl"
EVID = S3 / "_wp10_gold" / "citation-evidence.jsonl"
UNANS = S3 / "_wp7_e198" / "unanswerable.jsonl"
RAG_GOLD = S3 / "s1-rag-gold.jsonl"
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
ADDITIONS = S3 / "_wp10_index" / "corpus-additions.jsonl"

V2_KEYS = ("required_citations_v2", "gold_tier_v2", "gold_rebuild_v2")
GEM_TAIL = f', "gem_version": "{M.GEM_VERSION}"'

ART = re.compile(r"[#＃](第[一二三四五六七八九十百零〇]{1,6}条|[一二三四五六七八九十]{1,3}、)")
ART_ANY = re.compile(r"(第[一二三四五六七八九十百零〇]{1,6}条)")
PAGE_MARK = ("E线问答", "一问一答", "政策问答", "问答库", "Q&A")


# ------------------------------------------------------------------ 小工具
def norm_title(s: str) -> str:
    s = (s or "").replace("《", "").replace("》", "")
    return re.sub(r"[\s\u00a0\u3000（）()〔〕\[\]【】，。、；：·\-—_/]+", "", s)


def old_article(cit: str) -> str:
    m = ART.search(cit or "")
    if m:
        return m.group(1)
    return ""


def old_kind(cit: str) -> str:
    return "page" if any(m in (cit or "") for m in PAGE_MARK) else "file"


def resolve_old(cit: str, docs: dict) -> tuple[str, str]:
    """把旧引用串对到语料文件（标题包含关系，取最长命中）。返回 (doc_id, how)。"""
    nt = norm_title(cit)
    if not nt:
        return "", "empty"
    best, best_len = "", 0
    for did, d in docs.items():
        dt = norm_title(d["title"])
        if len(dt) < 6:
            continue
        if dt in nt and len(dt) > best_len:
            best, best_len = did, len(dt)
    if best:
        return best, "title_in_cite"
    for did, d in docs.items():
        dt = norm_title(d["title"])
        if len(dt) >= 8 and nt in dt and len(nt) > best_len:
            best, best_len = did, len(nt)
    return best, ("cite_in_title" if best else "unresolved")


# ------------------------------------------------------------------ 1) 评测集 v1.1
def build_set(base_lines: list[str], v2_lines: list[str]) -> dict:
    if len(base_lines) != len(v2_lines):
        raise SystemExit(f"[拒绝] base {len(base_lines)} 条 vs v2 {len(v2_lines)} 条，数量不一致")
    out, prefix_ok = [], 0
    for b, v in zip(base_lines, v2_lines):
        bi, vi = json.loads(b), json.loads(v)
        # 断言 1：id 对齐
        if bi["id"] != vi["id"]:
            raise SystemExit(f"[拒绝] id 顺序错位：{bi['id']} vs {vi['id']}")
        # 断言 2：v 行 = b 行去尾 '}' 的字节前缀 + ',' + v2 三字段 + '}'
        head = b[:-1]
        ok = v.startswith(head) and len(v) > len(head) and v[len(head)] == ","
        if not ok:
            raise SystemExit(f"[拒绝] {bi['id']} 的 v2 行不是 base 行的字节前缀扩展，无法保证逐字保留")
        prefix_ok += 1
        # 断言 3：base 的键在 v2 里原样且顺序靠前
        if list(vi.keys())[:len(bi)] != list(bi.keys()):
            raise SystemExit(f"[拒绝] {bi['id']} 键顺序不一致")
        if {k: vi[k] for k in bi} != bi:
            raise SystemExit(f"[拒绝] {bi['id']} 原字段值被改动")
        tail = v[len(head):-1]                      # ',"required_citations_v2":…,"gold_rebuild_v2":{…}'
        for k in V2_KEYS:
            if f'"{k}"' not in tail:
                raise SystemExit(f"[拒绝] {bi['id']} v2 尾巴缺字段 {k}")
        line = head + tail + GEM_TAIL + "}"
        rec = json.loads(line)                      # 语法自检
        if list(rec.keys())[:len(bi)] != list(bi.keys()) or list(rec.keys())[-1] != "gem_version":
            raise SystemExit(f"[拒绝] {bi['id']} 拼接后字段顺序异常")
        if {k: rec[k] for k in bi} != bi:
            raise SystemExit(f"[拒绝] {bi['id']} 拼接后原字段被改动")
        out.append(line)
    return {"lines": out, "prefix_ok": prefix_ok}


# ------------------------------------------------------------------ 2) rag gold v2
def build_rag_gold(rag_lines: list[str], v2_by_id: dict, docs: dict, add_ids: set) -> dict:
    out, stats = [], {"same": 0, "changed": 0, "dropped": 0, "added": 0,
                      "no_doc_id": 0, "items_without_doc_id": 0, "n": len(rag_lines),
                      "old_docs_total": 0, "new_docs_total": 0}
    for ln in rag_lines:
        rec = json.loads(ln)
        iid = rec["query_id"]
        v = v2_by_id.get(iid)
        if v is None:
            raise SystemExit(f"[拒绝] rag gold 的 {iid} 在 v2 里找不到对应条目")
        cites = v["required_citations_v2"]
        gd_v2 = []
        for c in cites:
            if not c.get("doc_id"):
                stats["no_doc_id"] += 1
            gd_v2.append({
                "doc_id": c.get("doc_id"),
                "doc_type": c.get("doc_type"),
                "cite": c.get("cite", ""),
                "file": c.get("file", ""),
                "article": c.get("article", ""),
                "tier": c.get("tier"),
                "in_corpus": bool(c.get("doc_id")) and c.get("doc_id") in docs,
                "source_url": c.get("source_url", ""),
            })
        old_docs = [d["doc_id"] for d in rec.get("gold_docs", [])]
        new_docs = [d["doc_id"] for d in gd_v2 if d.get("doc_id")]
        stats["old_docs_total"] += len(old_docs)
        stats["new_docs_total"] += len(new_docs)
        changed = sorted(set(old_docs)) != sorted(set(new_docs))
        dropped = sorted(set(old_docs) - set(new_docs))
        added = sorted(set(new_docs) - set(old_docs))
        if changed:
            stats["changed"] += 1
            stats["dropped"] += len(dropped)
            stats["added"] += len(added)
        else:
            stats["same"] += 1
        if not new_docs:
            stats["items_without_doc_id"] += 1
        tier = v["gold_tier_v2"]
        extra = {
            "gold_docs_v2": gd_v2,
            "required_citations_v2": cites,
            "gold_tier_v2": tier,
            "gold_rebuild_v2": v["gold_rebuild_v2"],
            "answerability_v2": "可答" if tier == "rebuilt" else "部分可答（引用正文未全入索引）",
            "retrieval_gold_changed": changed,
            "dropped_docs": dropped,
            "added_docs": added,
            "gem_version": M.GEM_VERSION,
        }
        out.append(ln[:-1] + ", " + ", ".join(f'"{k}": {json.dumps(val, ensure_ascii=False)}'
                                              for k, val in extra.items()) + "}")
        json.loads(out[-1])
    return {"lines": out, "stats": stats}


# ------------------------------------------------------------------ 3) 引用明细归类
def build_diff(base: list[dict], v2: list[dict], evid: list[dict], docs: dict) -> dict:
    ev = {(e["id"], e["idx"]): e for e in evid}
    rows = []
    for b, g in zip(base, v2):
        for i, (oc, nc) in enumerate(zip(b["expected"]["required_citations"],
                                         g["required_citations_v2"]), 1):
            e = ev.get((b["id"], i), {})
            how = e.get("article_how") or ""
            oa, na = old_article(oc), (nc.get("article") or "")
            odid, ohow = resolve_old(oc, docs)
            ndid = nc.get("doc_id")
            okt, nkt = old_kind(oc), ("page" if nc.get("doc_type") == "qa_page" else "file")
            needs = nc.get("tier") == "needs_corpus_add"
            no_doc = not ndid
            is_page_sub = bool(e.get("page_substitute"))
            if how == "article_switch":
                cls = "条款号变更"
            elif is_page_sub and no_doc:
                cls = "file→page 替代（新页面未入库）"
            elif is_page_sub:
                cls = "file→page 替代（新页面已入库）"
            elif needs and no_doc:
                cls = ("页面级引用（页面未入库）" if okt == "page"
                       else "改引未入库官方页")
            elif how == "qa_body" or (okt == "page" and nkt == "page"):
                cls = "页面级引用（写法归一）"
            elif oa and not na:
                cls = "条款号丢失（需复核）"
            elif not oa and na:
                cls = "补条款号"
            else:
                cls = "文件级引用（写法归一）"
            if odid and ndid and odid != ndid and cls.startswith("文件级"):
                cls = "换文件"
            rows.append({
                "id": b["id"], "idx": i, "class": cls,
                "old": oc, "new_cite": nc.get("cite", ""),
                "old_article": oa, "new_article": na,
                "old_kind": okt, "new_kind": nkt,
                "old_resolved_doc": odid, "old_resolve_how": ohow,
                "new_doc_id": ndid, "new_doc_type": nc.get("doc_type"),
                "tier": nc.get("tier"), "page_substitute": bool(e.get("page_substitute")),
                "article_how": how, "note": e.get("note", ""),
                "text_identical": oc == nc.get("cite", ""),
            })
    from collections import Counter
    return {"rows": rows, "by_class": dict(Counter(r["class"] for r in rows)),
            "items_changed": sum(1 for b, g in zip(base, v2)
                                 if b["expected"]["required_citations"]
                                 != [c.get("cite") for c in g["required_citations_v2"]]),
            "items_total": len(base)}


# ------------------------------------------------------------------ 4) proposed_changes
def concrete_tokens(text: str) -> list[str]:
    """金标答案里出现的「材料外具体值」类 token（电话/金额/工作日/比例）。"""
    pats = [(r"0\d{2,3}[-－]\d{7,8}", "固话"), (r"1[3-9]\d{9}", "手机"),
            (r"\d+\s*元", "金额"), (r"\d+\s*个?工作日", "时限"),
            (r"\d{4}\s*年\s*\d{1,2}\s*月", "具体年月"), (r"\d+(\.\d+)?%", "比例")]
    out = []
    for p, name in pats:
        for m in re.findall(p, text or ""):
            out.append(f"{name}:{m}")
    return out


def build_proposals(base: list[dict], v2: list[dict], evid: list[dict], unans: list[dict],
                    diff_rows: list[dict]) -> list[dict]:
    props: list[dict] = []
    n = 0
    un = {u["id"]: u for u in unans}

    # ---- A. 5 条「不可回答」改标
    five = [b for b in base if "不可" in (b.get("sub_scenario") or "")]
    if len(five) != 5:
        raise SystemExit(f"[拒绝] 期望 5 条「不可回答」标注，实得 {len(five)} 条")
    for b in five:
        n += 1
        ga = b["expected"].get("gold_answer") or ""
        toks = concrete_tokens(ga)
        u = un.get(b["id"], {})
        props.append({
            "change_id": f"PC-{n:03d}",
            "kind": "unanswerable_label",
            "target": {"file": "versions/s1-eval-set-v1.1.jsonl",
                       "also": "s1-eval-set-v1.jsonl（正式集，本轮不动）",
                       "path": "/sub_scenario"},
            "id": b["id"],
            "query": b.get("query", ""),
            "status": "proposed",
            "applied": False,
            "requires_user_approval": True,
            "current": {"sub_scenario": b.get("sub_scenario"),
                        "output_type": b["expected"].get("output_type"),
                        "gold_answer_chars": len(ga)},
            "proposed": {"sub_scenario": "部分可答",
                         "answerability_v1_1": "partial",
                         "note": "金标给的是实质答复；标成「不可回答」会把它从 r_citation 分母剔除、"
                                 "并计入拒答分母，导致两个口径同时失真"},
            "ops": [{"op": "replace", "path": "/sub_scenario",
                     "from": b.get("sub_scenario"), "to": "部分可答"},
                    {"op": "add", "path": "/answerability_v1_1", "value": "partial"}],
            "evidence": {
                "gold_answer_has_concrete_values": toks,
                "scorer_rule": "score_s1_eval_v2.py:761 is_unans = \"不可\" in sub；"
                               ":789 refusal_correct = shape_ok if is_unans else (not dodge)",
                "refusal_rubric": "refusal_shape_ok 要求命中核实路径且**不含材料外具体数字/时限/费用**；"
                                  "而这些条目的金标答案本身就写着上述具体值 → 标注与金标自相矛盾",
                "wp7_judgement": (u.get("refusal_reasons") or [""])[0] if u else "",
                "wp7_label_in_set": u.get("label_in_set"),
            },
            "impact": {"r_citation_denominator": "95 → 100",
                       "refusal_denominator": "5 → 0（需另建 ≥30 条专用拒答集）",
                       "headline": "WP7 的「拒答正确率 1/5=20%」将不再成立为 S1 主指标之一"},
            "risk": "medium",
            "alternative": {"proposal": "保留「不可回答」，但把 gold_answer 改写成"
                                        "「核实路径 + 不给材料外具体值」式答复",
                            "tradeoff": "要重写 5 条金标正文，且与 required_citations 的逐字 quote 冲突"},
        })

    # ---- B. 2 条条款号修正
    switches = [e for e in evid if e.get("article_how") == "article_switch"]
    if len(switches) != 2:
        raise SystemExit(f"[拒绝] 期望 2 条条款号修正，实得 {len(switches)} 条")
    by_id = {b["id"]: b for b in base}
    for e in switches:
        n += 1
        b = by_id[e["id"]]
        i = e["idx"] - 1
        old_c = b["expected"]["required_citations"][i]
        oa = old_article(old_c)
        na = e.get("article") or ""
        gold = b["expected"].get("gold_answer") or ""
        # 独立复核：金标正文自己有没有引用旧条款号 / 是否两条都要
        gold_mentions_old = bool(oa and oa in gold)
        dup = sum(1 for c in v2_by_id[e["id"]]["required_citations_v2"]
                  if c.get("cite") == e.get("cite"))
        props.append({
            "change_id": f"PC-{n:03d}",
            "kind": "article_number",
            "target": {"file": "versions/s1-eval-set-v1.1.jsonl",
                       "also": "_wp10_gold/eval-100-set-v2.jsonl（候选，未并入）",
                       "path": f"/required_citations_v2/{i}"},
            "id": e["id"],
            "query": b.get("query", ""),
            "status": "proposed",
            "applied": False,
            "requires_user_approval": True,
            "current": {"cite": old_c, "article": oa,
                        "quote": (e.get("quote") or "")[:120]},
            "proposed": {"cite": e.get("cite"), "article": na,
                         "reason": e.get("note")},
            "ops": [{"op": "replace", "path": f"/required_citations_v2/{i}/cite",
                     "from": e.get("replaces"), "to": e.get("cite")},
                    {"op": "replace", "path": f"/required_citations_v2/{i}/article",
                     "from": oa, "to": na}],
            "evidence": {
                "corpus_doc_id": e.get("doc_id"),
                "match_offset": (e.get("match") or {}).get("offset"),
                "context": (e.get("match") or {}).get("context", "")[:200],
                "gold_answer_mentions_old_article": gold_mentions_old,
                "gold_answer_excerpt": (gold[max(0, gold.find(oa) - 60): gold.find(oa) + 90]
                                        if gold_mentions_old else ""),
                "forbidden_claims": (b["expected"].get("forbidden_claims") or [])[:3],
                "duplicate_cites_after_fix": dup,
            },
            "impact": {"same_doc_duplicate_cite": dup > 1,
                       "note": "修正后该条会出现 2 条完全相同的引用串 → 评分时按重复计，需去重或改回"},
            "risk": "high" if gold_mentions_old else "medium",
            "recommendation": "hold" if gold_mentions_old else "apply",
            "rationale": ("金标正文并列表述了旧条款号，且 forbidden_claims 明确禁止写错条文号；"
                          "仅因「新条款 quote 分更高」就改号，会把金标正文与引用推向互斥 → 建议人工裁定，先不并入"
                          if gold_mentions_old else
                          "旧条款号在该文件正文里确不存在，改号有正文逐字依据"),
        })

    # ---- C. 派生发现：重复引用（自 v2 产物产生，属候选自身缺陷）
    for e in switches:
        n += 1
        rec = v2_by_id[e["id"]]
        props.append({
            "change_id": f"PC-{n:03d}",
            "kind": "duplicate_citation",
            "target": {"file": "versions/s1-eval-set-v1.1.jsonl",
                       "path": "/required_citations_v2"},
            "id": e["id"],
            "status": "proposed",
            "applied": False,
            "requires_user_approval": True,
            "current": {"cites": [c.get("cite") for c in rec["required_citations_v2"]]},
            "proposed": {"cites": sorted({c.get("cite") for c in rec["required_citations_v2"]}),
                         "note": "去重后保留 1 条；或按 PC 修正条款号后天然不重复"},
            "ops": [{"op": "dedupe", "path": "/required_citations_v2",
                     "by": "cite"}],
            "evidence": {"derived_from": "PC-0xx 条款号修正的副作用",
                         "scorer_effect": "重复引用不会提高 r_citation（集合语义），但会让"
                                          "「引用条数」类统计虚高"},
            "impact": {"counts_affected": "citations 123 → 121"},
            "risk": "low",
            "recommendation": "apply_after_pc",
        })
    return props


# ------------------------------------------------------------------ 主流程
def main() -> int:
    force = "--force" in sys.argv
    sys.stdout.reconfigure(encoding="utf-8")
    M.load_lock()

    base_lines = M.read_raw_lines(BASE_SET)
    v2_lines = M.read_raw_lines(V2_GOLD)
    rag_lines = M.read_raw_lines(RAG_GOLD)
    base = [json.loads(x) for x in base_lines]
    v2 = [json.loads(x) for x in v2_lines]
    evid = M.read_jsonl(EVID)
    unans = M.read_jsonl(UNANS)
    docs = {d["doc_id"]: d for d in M.read_jsonl(CORPUS)}
    add_ids = {d["doc_id"] for d in M.read_jsonl(ADDITIONS)}

    set_out = build_set(base_lines, v2_lines)
    global v2_by_id
    v2_by_id = {x["id"]: x for x in v2}
    rag_out = build_rag_gold(rag_lines, v2_by_id, docs, add_ids)
    diff = build_diff(base, v2, evid, docs)
    props = build_proposals(base, v2, evid, unans, diff["rows"])

    payload = {
        "s1-eval-set-v1.1.jsonl": set_out["lines"],
        "s1-rag-gold-v2.jsonl": rag_out["lines"],
        "proposed_changes.jsonl": [M.dump_line(p) for p in props],
        "citation-diff.jsonl": [M.dump_line(r) for r in diff["rows"]],
    }
    outs = []
    for name, lines in payload.items():
        b = M.lines_bytes(lines)                 # 与 write_text 落盘字节一致（CRLF）
        outs.append({"name": name, "lines": len(lines), "bytes": len(b),
                     "sha256": M.sha256_bytes(b), "md5": M.md5_bytes(b)})
    content_digest = M.sha256_bytes(
        "\n".join(f"{o['name']}:{o['sha256']}:{o['lines']}" for o in outs).encode("utf-8"))

    from collections import Counter
    manifest = {
        "schema": "wp11-versions-manifest-1",
        "generator": "build_versions.py",
        "run_id": M.run_id(),
        "generated_at": M.now_iso(),
        "activation": "inactive：本目录不被任何 loader 默认引用；正式集 s1-eval-set-v1.jsonl 未改",
        "eval_set": {
            "file": "s1-eval-set-v1.1.jsonl", "items": len(set_out["lines"]),
            "base": str(BASE_SET.relative_to(S3)),
            "base_sha256": M.sha256_file(BASE_SET),
            "v2_source": str(V2_GOLD.relative_to(S3)),
            "v2_source_sha256": M.sha256_file(V2_GOLD),
            "append_fields": list(V2_KEYS) + ["gem_version"],
            "byte_prefix_assertions": set_out["prefix_ok"],
            "fields_preserved_verbatim": True,
        },
        "rag_gold": {
            "file": "s1-rag-gold-v2.jsonl", "items": len(rag_out["lines"]),
            "base": str(RAG_GOLD.relative_to(S3)),
            "base_sha256": M.sha256_file(RAG_GOLD),
            "note": "_wp7_e198/ 内没有独立的 rag gold 副本（已核）；WP7/WP10 的 RAG 评测读的就是 "
                    "s3-eval/s1-rag-gold.jsonl（53 条），故以此派生",
            "stats": rag_out["stats"],
            "answerability_v2_derivation": "gold_tier_v2==rebuilt → 可答；否则 → 部分可答（引用正文未全入索引）",
        },
        "proposed_changes": {"file": "proposed_changes.jsonl", "n": len(props),
                             "by_kind": dict(Counter(p["kind"] for p in props)),
                             "applied": 0,
                             "note": "全部 applied=false；本轮不改任何正式集"},
        "citation_diff": {"file": "citation-diff.jsonl", "n": len(diff["rows"]),
                          "by_class": diff["by_class"],
                          "items_with_text_change": diff["items_changed"],
                          "items_total": diff["items_total"]},
        "gold_tiers": dict(Counter(x["gold_tier_v2"] for x in v2)),
        "cite_tiers": dict(Counter(e["tier"] for e in evid)),
        "gem_version": {"value": M.GEM_VERSION,
                        "meaning": "gold-eval-merge 合并代号，与评测集 v1.1 同步；"
                                   "缺此字段＝v1 旧口径（直接吃 required_citations）",
                        "applies_to": ["s1-eval-set-v1.1.jsonl", "s1-rag-gold-v2.jsonl"]},
        "sources_lock": {"file": "sources.lock.json",
                         "sha256": M.sha256_file(M.LOCK_PATH) if M.LOCK_PATH.exists() else ""},
        "outputs": outs,
        "content_digest": content_digest,
    }

    OUTDIR.mkdir(parents=True, exist_ok=True)
    mf_p = OUTDIR / "versions-manifest.json"
    if mf_p.exists() and not force:
        old = json.loads(mf_p.read_text("utf-8"))
        if old.get("content_digest") == content_digest:
            print(f"[versions] 幂等命中：内容未变（content_digest={content_digest[:16]}…），不重写")
            print_plan(manifest)
            return 0
    for name, lines in payload.items():
        M.assert_inside(OUTDIR / name)
        M.write_text(OUTDIR / name, "\n".join(lines) + "\n")
    sums = "\n".join(f"{o['sha256']}  {o['name']}" for o in outs) + "\n"
    M.write_text(OUTDIR / "SHA256SUMS.txt", sums)
    manifest["sha256sums"] = {"bytes": len(M.crlf(sums).encode()),
                              "sha256": M.sha256_bytes(M.crlf(sums).encode())}
    M.write_json(mf_p, manifest)
    print_plan(manifest)
    ok = M.print_md5_table(M.load_lock(create=False), "生成 versions 后：源文件相对基线")
    return 0 if ok else 1


def print_plan(mf: dict) -> None:
    print("=" * 78)
    print("versions/ 版本化产物")
    print("=" * 78)
    print(f"  {'产物':<30}{'行':>5}{'字节':>10}  sha256")
    for o in mf["outputs"]:
        print(f"  {o['name']:<30}{o['lines']:>5}{o['bytes']:>10}  {o['sha256'][:32]}…")
    print("-" * 78)
    e = mf["eval_set"]
    print(f"  评测集 v1.1：{e['items']} 条；追加字段 {e['append_fields']}；"
          f"字节前缀断言 {e['byte_prefix_assertions']}/{e['items']}")
    r = mf["rag_gold"]
    s = r["stats"]
    print(f"  rag gold v2：{r['items']} 条；doc 集合变化 {s['changed']} 条"
          f"（-{s['dropped']}/+{s['added']}），不变 {s['same']} 条")
    d = mf["citation_diff"]
    print(f"  引用明细：{d['n']} 条（文本变化条目 {d['items_with_text_change']}/{d['items_total']}）")
    for k, v in sorted(d["by_class"].items(), key=lambda x: -x[1]):
        print(f"      {k:<22}{v:>4}")
    p = mf["proposed_changes"]
    print(f"  建议变更：{p['n']} 条（applied={p['applied']}）{p['by_kind']}")
    print(f"  gold_tier_v2={mf['gold_tiers']}  cite_tier={mf['cite_tiers']}")
    print(f"  gem_version={mf['gem_version']['value']}")
    print(f"  content_digest={mf['content_digest']}")


if __name__ == "__main__":
    sys.exit(main())
