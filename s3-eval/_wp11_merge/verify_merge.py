# -*- coding: utf-8 -*-
"""一键校验「版本化合并就绪包」（只读，不写任何正式产物）。

校验项
------
    S1  源基线   18 个登记源的 md5 与 sources.lock.json 完全一致（原文件全程未变）
    S2  版本目录  versions/* 的 sha256 与 versions-manifest.json 一致，content_digest 可复算
    S3  逐字保留  s1-eval-set-v1.1.jsonl 每行 = base 行字节前缀 + "," + v2 尾巴 + gem_version
    S4  v2 一致性 required_citations_v2 / gold_tier_v2 / gold_rebuild_v2 与
                 _wp10_gold/eval-100-set-v2.jsonl **深度相等**；口径计数 53/47、123(67/56)、38、2
    S5  rag gold  s1-rag-gold-v2.jsonl 行 = base 行前缀扩展；doc_id 全部可在语料/补语料里落地
    S6  建议变更  9 条全部 applied=false；恰好覆盖 5 条「不可回答」+2 条条款号修正；
                 并反证「未生效」：v1.1 里这 5 条的 sub_scenario 仍是「不可回答」
    S7  语料 v1.1 corpus-v1.1/ 行数 116=71+45、逐行等于源、SHA256SUMS 可核、
                 base 副本与 _cache/s1kb/corpus.jsonl **字节相同**（未覆盖原文件）
    S8  未激活    全仓 .py 里没有任何 loader 引用 s1-eval-set-v1.1 / corpus-v1.1 /
                 s1-rag-gold-v2（默认路径仍指旧产物）
    S9  幂等      重新在内存里合一遍语料，content_digest 与已并入 manifest 相同

用法
----
    python _wp11_merge\\verify_merge.py
    python _wp11_merge\\verify_merge.py --json    # 额外打印机器可读结果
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
VERS = HERE / "versions"
CORP = HERE / "corpus-v1.1"
OUTDIR = HERE / "verify"

BASE_SET = S3 / "_wp7_e198" / "eval-100" / "eval-100-set.jsonl"
V2_GOLD = S3 / "_wp10_gold" / "eval-100-set-v2.jsonl"
EVID = S3 / "_wp10_gold" / "citation-evidence.jsonl"
UNANS = S3 / "_wp7_e198" / "unanswerable.jsonl"
RAG_GOLD = S3 / "s1-rag-gold.jsonl"
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
ADDITIONS = S3 / "_wp10_index" / "corpus-additions.jsonl"

RESULTS: list[dict] = []


def chk(section: str, name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append({"section": section, "check": name, "ok": bool(ok), "detail": str(detail)})
    print(f"  [{'PASS' if ok else 'FAIL'}] {section} {name}" + (f"  — {detail}" if detail else ""))
    return ok


def skip(section: str, name: str, detail: str = "") -> bool:
    RESULTS.append({"section": section, "check": name, "ok": None, "detail": str(detail)})
    print(f"  [SKIP] {section} {name}" + (f"  — {detail}" if detail else ""))
    return True


# ------------------------------------------------------------------ S1
def s1_sources() -> bool:
    print("\n== S1 源基线（18 个登记源，全程只读）==")
    lock = M.load_lock(create=False)
    if not lock:
        return chk("S1", "sources.lock.json 存在", False, "缺锁文件")
    rows = M.md5_table(lock)
    frozen = [r for r in rows if r["kind"] == "frozen"]
    bad = [r["rel"] for r in rows if r["fail"]]
    ok = chk("S1", f"frozen 源 {len(frozen)} 个 md5 == 基线", not bad,
             "全部一致（正式集/语料/历史产物零改动）" if not bad else f"变化：{bad}")
    drift = [r for r in rows if r["kind"] == "reference" and r["status"].startswith("漂移")]
    if drift:
        skip("S1", f"reference 漂移 {len(drift)} 个",
             f"{[r['rel'] for r in drift]}（脚本类，非本包写入；不计入失败）")
        for r in drift:
            print(f"        {r['rel']}: 基线 {r['lock']} → 当前 {r['now']}")
    return ok


# ------------------------------------------------------------------ S2
def s2_versions() -> bool:
    print("\n== S2 版本目录哈希 ==")
    mf_p = VERS / "versions-manifest.json"
    if not mf_p.exists():
        return chk("S2", "versions-manifest.json 存在", False)
    mf = json.loads(mf_p.read_text("utf-8"))
    ok = True
    for o in mf["outputs"]:
        p = VERS / o["name"]
        good = p.exists() and M.sha256_file(p) == o["sha256"] and \
            len(M.read_raw_lines(p)) == o["lines"]
        ok &= chk("S2", f"{o['name']} sha256+行数", good,
                  f"{o['lines']} 行" if good else "哈希或行数不符")
    digest = M.sha256_bytes(
        "\n".join(f"{o['name']}:{M.sha256_file(VERS / o['name'])}:{o['lines']}"
                  for o in mf["outputs"]).encode("utf-8"))
    ok &= chk("S2", "content_digest 可复算", digest == mf["content_digest"], digest[:24] + "…")
    ok &= chk("S2", "gem_version 唯一且为常量",
              all(json.loads(x)["gem_version"] == M.GEM_VERSION for x in
                  M.read_raw_lines(VERS / "s1-eval-set-v1.1.jsonl")))
    return ok


# ------------------------------------------------------------------ S3/S4
def s3_s4_eval_set() -> bool:
    print("\n== S3 评测集 v1.1：原有字段逐字保留 ==")
    base_l = M.read_raw_lines(BASE_SET)
    v2_l = M.read_raw_lines(V2_GOLD)
    new_l = M.read_raw_lines(VERS / "s1-eval-set-v1.1.jsonl")
    ok = chk("S3", "行数 100", len(new_l) == 100 == len(base_l), f"{len(new_l)}")
    ok &= chk("S3", "id 顺序与 base 完全一致",
              [json.loads(x)["id"] for x in new_l] == [json.loads(x)["id"] for x in base_l])
    bad_prefix, bad_keys, bad_val, bad_tail = [], [], [], []
    for b, n in zip(base_l, new_l):
        head = b[:-1]
        if not (n.startswith(head) and n[len(head)] == ","):
            bad_prefix.append(json.loads(b)["id"])
            continue
        nb, nn = json.loads(b), json.loads(n)
        if list(nn.keys())[:len(nb)] != list(nb.keys()):
            bad_keys.append(nb["id"])
        if {k: nn[k] for k in nb} != nb:
            bad_val.append(nb["id"])
        tail = n[len(head):-1]
        if not all(f'"{k}"' in tail for k in
                   ("required_citations_v2", "gold_tier_v2", "gold_rebuild_v2")):
            bad_tail.append(nb["id"])
        if list(nn.keys())[len(nb):] != ["required_citations_v2", "gold_tier_v2",
                                         "gold_rebuild_v2", "gem_version"]:
            bad_tail.append(nb["id"])
    ok &= chk("S3", "每行 = base 字节前缀 + ',' + v2 尾巴", not bad_prefix, f"异常 {bad_prefix[:3]}")
    ok &= chk("S3", "原有字段键序未变", not bad_keys, f"异常 {bad_keys[:3]}")
    ok &= chk("S3", "原有字段值未变", not bad_val, f"异常 {bad_val[:3]}")
    ok &= chk("S3", "追加字段齐全且顺序固定", not bad_tail, f"异常 {bad_tail[:3]}")

    print("\n== S4 v2 字段与候选文件深度一致 + 口径计数 ==")
    v2_by = {json.loads(x)["id"]: json.loads(x) for x in v2_l}
    evid = M.read_jsonl(EVID)
    diff = []
    for n in new_l:
        r = json.loads(n)
        s = v2_by[r["id"]]
        for k in ("required_citations_v2", "gold_tier_v2", "gold_rebuild_v2"):
            if r[k] != s[k]:
                diff.append((r["id"], k))
    ok &= chk("S4", "3 个 v2 字段与 eval-100-set-v2.jsonl 深度相等", not diff, f"差异 {diff[:3]}")
    recs = [json.loads(x) for x in new_l]
    tier = Counter(r["gold_tier_v2"] for r in recs)
    ctier = Counter(e["tier"] for e in evid)
    ncite = sum(len(r["required_citations_v2"]) for r in recs)
    nsub = sum(1 for e in evid if e.get("page_substitute"))
    nsw = sum(1 for e in evid if e.get("article_how") == "article_switch")
    ok &= chk("S4", "gold_tier_v2 = rebuilt 53 / needs_corpus_add 47",
              tier == {"rebuilt": 53, "needs_corpus_add": 47}, dict(tier))
    ok &= chk("S4", "引用 123 条 = rebuilt 67 + needs 56",
              (ncite, ctier["rebuilt"], ctier["needs_corpus_add"]) == (123, 67, 56),
              f"{ncite}/{ctier['rebuilt']}/{ctier['needs_corpus_add']}")
    ok &= chk("S4", "页面替代 38 条 / 条款号修正 2 条", nsub == 38 and nsw == 2,
              f"{nsub}/{nsw}")
    ndoc = sum(1 for r in recs for c in r["required_citations_v2"] if c.get("doc_id"))
    ok &= chk("S4", "可落地 doc_id 的引用 = 68（rebuilt 67 + s1b 索引 1）", ndoc == 68, f"{ndoc}")
    no_rebuilt_doc = [(r["id"], c.get("cite")) for r in recs
                      for c in r["required_citations_v2"]
                      if c.get("tier") == "rebuilt" and not c.get("doc_id")]
    ok &= chk("S4", "所有 rebuilt 引用都有 doc_id", not no_rebuilt_doc, f"{no_rebuilt_doc[:2]}")
    return ok


# ------------------------------------------------------------------ S5
def s5_rag_gold() -> bool:
    print("\n== S5 rag gold v2 ==")
    base_l = M.read_raw_lines(RAG_GOLD)
    new_l = M.read_raw_lines(VERS / "s1-rag-gold-v2.jsonl")
    ok = chk("S5", "行数 53", len(new_l) == 53 == len(base_l), f"{len(new_l)}")
    bad_p, bad_v = [], []
    docs = {d["doc_id"] for d in M.read_jsonl(CORPUS)} | {d["doc_id"] for d in M.read_jsonl(ADDITIONS)}
    miss = []
    for b, n in zip(base_l, new_l):
        nb, nn = json.loads(b), json.loads(n)
        if not (n.startswith(b[:-1]) and n[len(b) - 1] == ","):
            bad_p.append(nb["query_id"])
        if {k: nn[k] for k in nb} != nb:
            bad_v.append(nb["query_id"])
        for d in nn["gold_docs_v2"]:
            if d.get("doc_id") and d["doc_id"] not in docs:
                miss.append((nb["query_id"], d["doc_id"]))
    ok &= chk("S5", "每行 = base 字节前缀扩展（原字段逐字保留）", not bad_p and not bad_v,
              f"前缀异常 {bad_p[:3]} 值异常 {bad_v[:3]}")
    ok &= chk("S5", "gold_docs_v2 的 doc_id 全部可在语料/补语料落地", not miss, f"缺 {miss[:3]}")
    recs = [json.loads(x) for x in new_l]
    ch = sum(1 for r in recs if r["retrieval_gold_changed"])
    ok &= chk("S5", "检索金标变化条数 36 / 不变 17", ch == 36, f"变化 {ch} 条")
    ok &= chk("S5", "gem_version 一致",
              all(r["gem_version"] == M.GEM_VERSION for r in recs))
    return ok


# ------------------------------------------------------------------ S6
def s6_proposals() -> bool:
    print("\n== S6 建议变更（不直接改）==")
    props = M.read_jsonl(VERS / "proposed_changes.jsonl")
    ok = chk("S6", "共 9 条", len(props) == 9, f"{len(props)}")
    ok &= chk("S6", "全部 applied=false", all(p["applied"] is False for p in props))
    kinds = Counter(p["kind"] for p in props)
    ok &= chk("S6", "5 改标 + 2 条款号 + 2 派生",
              kinds == {"unanswerable_label": 5, "article_number": 2,
                        "duplicate_citation": 2}, dict(kinds))
    recs = {json.loads(x)["id"]: json.loads(x) for x in
            M.read_raw_lines(VERS / "s1-eval-set-v1.1.jsonl")}
    five = {i for i, r in recs.items() if "不可" in (r.get("sub_scenario") or "")}
    prop5 = {p["id"] for p in props if p["kind"] == "unanswerable_label"}
    ok &= chk("S6", "改标对象 = 集内 5 条「不可回答」", five == prop5, f"{sorted(prop5)}")
    ok &= chk("S6", "反证未生效：v1.1 里这 5 条仍是「不可回答」",
              all(recs[i]["sub_scenario"] == "不可回答" for i in prop5))
    sw = {p["id"] for p in props if p["kind"] == "article_number"}
    ok &= chk("S6", "条款号修正对象 = s1-real-0015 / s1-real-0037",
              sw == {"s1-real-0015", "s1-real-0037"}, f"{sorted(sw)}")
    for p in props:
        if p["kind"] == "article_number":
            chk("S6", f"{p['id']} 建议处置={p['recommendation']}（risk={p['risk']}）",
                p["recommendation"] in ("apply", "hold"), p.get("rationale", "")[:60])
    return ok


# ------------------------------------------------------------------ S7
def s7_corpus() -> bool:
    print("\n== S7 语料 v1.1 ==")
    if not CORP.exists():
        return skip("S7", "已并入 corpus-v1.1/",
                    "当前未并入（dry-run 状态，属正常）；--apply 后本段必须 PASS")
    mf = json.loads((CORP / "manifest.json").read_text("utf-8"))
    base_l = M.read_raw_lines(CORPUS)
    add_l = M.read_raw_lines(ADDITIONS)
    merged = M.read_raw_lines(CORP / "corpus.jsonl")
    ok = chk("S7", "行数 116 = 71 + 45", len(merged) == 116 == len(base_l) + len(add_l),
             f"{len(merged)}")
    ok &= chk("S7", "前 71 行 == 原语料逐行", merged[:len(base_l)] == base_l)
    ok &= chk("S7", "后 45 行 == 补语料逐行", merged[len(base_l):] == add_l)
    ok &= chk("S7", "corpus-base-71.jsonl 与原语料字节相同",
              M.sha256_file(CORP / "corpus-base-71.jsonl") == M.sha256_file(CORPUS),
              M.sha256_file(CORP / "corpus-base-71.jsonl")[:24] + "…")
    ok &= chk("S7", "corpus-additions-45.jsonl 与补语料字节相同",
              M.sha256_file(CORP / "corpus-additions-45.jsonl") == M.sha256_file(ADDITIONS))
    sums = (CORP / "SHA256SUMS.txt").read_text("utf-8")
    ok_sums = all(M.sha256_file(CORP / ln.split("  ", 1)[1].strip()) == ln.split("  ", 1)[0]
                  for ln in sums.strip().splitlines())
    ok &= chk("S7", "SHA256SUMS.txt 逐条可核", ok_sums)
    cur = M.sha256_bytes(
        "\n".join(f"{o['name']}:{M.sha256_file(CORP / o['name'])}:{o['lines']}"
                  for o in mf["outputs"]).encode("utf-8"))
    ok &= chk("S7", "content_digest 可复算", cur == mf["content_digest"], cur[:24] + "…")
    ids = [d["doc_id"] for d in M.read_jsonl(CORP / "corpus.jsonl")]
    ok &= chk("S7", "116 个 doc_id 无重复", len(set(ids)) == 116, f"{len(set(ids))}")
    ok &= chk("S7", "归一视图 116 篇（供灌库）",
              len(M.read_raw_lines(CORP / "corpus.index.jsonl")) == 116)

    print("\n== S9 幂等 ==")
    import merge_corpus as MC  # noqa: PLC0415
    built = MC.build()
    ok &= chk("S9", "重算 content_digest == 已并入", built["content_digest"] == mf["content_digest"],
              built["content_digest"][:24] + "…")
    ok &= chk("S9", "交叉校验 vs _wp10_index 合并视图", built["cross"]["ok"] is True,
              built["cross"]["why"])
    return ok


# ------------------------------------------------------------------ S8
def s8_not_activated() -> bool:
    print("\n== S8 未激活（全仓 loader 默认路径仍指旧产物）==")
    needles = ("s1-eval-set-v1.1", "corpus-v1.1", "s1-rag-gold-v2", "gem_version")
    hits = []
    for p in S3.rglob("*.py"):
        rel = p.relative_to(S3).as_posix()
        if rel.startswith("_wp11_merge/") or rel.startswith("_archive/"):
            continue
        if any(seg in rel for seg in ("/.", "__pycache__", "_cache/s1kb/milvus")):
            continue
        try:
            txt = p.read_text("utf-8", errors="ignore")
        except OSError:
            continue
        for nd in needles:
            if nd in txt:
                hits.append((rel, nd))
    ok = chk("S8", "仓内 .py 无任何 loader 引用本包版本目录", not hits, f"{hits[:5]}")
    ok &= chk("S8", "s1-eval-set-v1.jsonl 字节未变",
              M.sha256_file(S3 / "s1-eval-set-v1.jsonl") ==
              next(s["sha256"] for s in M.load_lock(create=False)["sources"]
                   if s["rel"] == "s1-eval-set-v1.jsonl"))
    ok &= chk("S8", "_cache/s1kb/corpus.jsonl 字节未变",
              M.sha256_file(CORPUS) ==
              next(s["sha256"] for s in M.load_lock(create=False)["sources"]
                   if s["rel"] == "_cache/s1kb/corpus.jsonl"))
    return ok


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    print("=" * 78)
    print("verify_merge.py — 版本化合并就绪包一键校验（只读）")
    print("=" * 78)
    oks = [s1_sources(), s2_versions(), s3_s4_eval_set(), s5_rag_gold(),
           s6_proposals(), s7_corpus(), s8_not_activated()]
    ok = all(oks)
    OUTDIR.mkdir(parents=True, exist_ok=True)
    npass = sum(1 for r in RESULTS if r["ok"] is True)
    nfail = sum(1 for r in RESULTS if r["ok"] is False)
    nskip = sum(1 for r in RESULTS if r["ok"] is None)
    summary = {"schema": "wp11-verify-1", "generated_at": M.now_iso(),
               "result": "PASS" if ok else "FAIL",
               "counts": {"pass": npass, "fail": nfail, "skip": nskip},
               "sections": dict(zip(["S1", "S2", "S3/S4", "S5", "S6", "S7/S9", "S8"], oks)),
               "checks": RESULTS,
               "sources_lock_sha256": M.sha256_file(M.LOCK_PATH)}
    M.write_json(OUTDIR / "verify.json", summary)

    lines = ["# 合并就绪包校验报告（verify_merge.py）", "",
             f"> 生成 {summary['generated_at']} · 结论 **{summary['result']}** · "
             f"PASS {npass} / FAIL {nfail} / SKIP {nskip}", "",
             "| 段 | 校验项 | 结果 | 明细 |", "|---|---|---|---|"]
    for r in RESULTS:
        status = "PASS" if r["ok"] is True else ("FAIL" if r["ok"] is False else "SKIP")
        det = r["detail"].replace("|", "\\|")
        lines.append(f"| {r['section']} | {r['check']} | {status} | {det} |")
    lines += ["", "## 段级结论", ""]
    for k, v in summary["sections"].items():
        lines.append(f"- {k}: **{'PASS' if v else 'FAIL'}**")
    M.write_text(OUTDIR / "VERIFY-REPORT.md", "\n".join(lines) + "\n")
    print("\n" + "=" * 78)
    print(f"总结论：{'PASS' if ok else 'FAIL'}"
          f"（PASS {npass} / FAIL {nfail} / SKIP {nskip}）")
    print(f"报告：{(OUTDIR / 'VERIFY-REPORT.md').relative_to(S3)}；"
          f"JSON：{(OUTDIR / 'verify.json').relative_to(S3)}")
    print("=" * 78)
    if "--json" in sys.argv:
        print(json.dumps(summary["sections"], ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
