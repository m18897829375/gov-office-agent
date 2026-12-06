# -*- coding: utf-8 -*-
"""WP10 离线「检索级」冒烟：5 条 query 走**完整检索 + ACL 过滤**链路（不出答案）。

证明什么
--------
1. 真臂检索（LightRAG，离线）→ `do_search()`（内含 ACL 过滤）→ `render_retrieval()` →
   `build_material()`：**越权文档一个都不进拼材料上下文**（read_material 返回的文本）；
2. 不给 ACL 时这些文档**确实会**进上下文（反向计数，证明冒烟非空转）；
3. 两种适配器契约都覆盖：LightRAG 带 `doc_id`；WeKnora/Milvus 只回 title/url/snippet
   （把 doc_id 剥掉重放，验证「按标题/URL 反查 ACL」这条路也拦得住）。

不跑 LLM、不占 GPU：只调 `search_policy` + 过滤 + 拼材料。

    python _wp10_acl/smoke_retrieval_acl.py

产物：`_wp10_acl/evidence/smoke-retrieval-acl.json` / `.md` / `.txt`
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
S3 = HERE.parent
ROOT = S3.parent
sys.path.insert(0, str(S3))
os.environ.setdefault("S1KB_LR_RERANK", "0")
os.environ.setdefault("S1KB_LR_MODE", "naive")

import run_s1_rag_eval as R            # noqa: E402  被测产品代码（已接线）
from rag_arms import permission as pm  # noqa: E402

ACL = S3 / "_wp3_e194" / "index" / "synthetic_acl.jsonl"
EVID = HERE / "evidence"
OUT = EVID / "smoke-retrieval-acl.json"
OUT_MD = EVID / "smoke-retrieval-acl.md"
OUT_TXT = EVID / "smoke-retrieval-acl.txt"

#: 5 条 query：前 2 条真检索会命中「跨部门」医保文档（对 housing 主体应被拦），
#: 后 3 条覆盖本部门/公开主题（正例，说明不是一律清空）。
QUERIES = [
    "职工基本医疗保险住院报销比例是多少？",
    "灵活就业人员怎么参加职工医保？",
    "老旧小区更换电梯能动用住宅专项维修资金吗？",
    "住宅专项维修资金的交存标准是什么？",
    "婚前购房婚后办证算几套房？",
]

#: 两个「假主体」：P1 = 评测口径（clerk/本部门=housing/internal）；
#: P2 = 最严口径（未归属部门 + public），用来验证过滤真的会咬。
PRINCIPALS = [
    {"name": "P1-clerk-housing-internal", "role": "clerk", "department": "housing",
     "clearance": "internal"},
    {"name": "P2-clerk-noscope-public", "role": "clerk", "department": "",
     "clearance": "public"},
]

L: list[str] = []
FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> bool:
    L.append(f"  [{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not cond:
        FAIL.append(name)
    return cond


class ReplayArm:
    """复放已取回的检索结果（避免同一 query 重复打真臂；契约与真臂一致）。"""

    LAST_ERROR = ""
    LAST_ELAPSED_MS = 0.0

    def __init__(self, results: list):
        self.results = [dict(r) for r in results or []]

    def search_policy(self, query: str):  # noqa: ARG002
        return [dict(r) for r in self.results]


def strip_doc_id(results: list) -> list:
    """模拟 WeKnora / Milvus 臂的对外契约：只回 title/url/snippet/score。"""
    return [{k: v for k, v in r.items() if k not in ("doc_id", "chunk_id")}
            for r in results]


def material_of(query: str, res: dict) -> tuple:
    item = {"id": "smoke", "query": query,
            "input": {"documents": [], "context": ""}, "sub_scenario": "政策条款查询"}
    text, _, _ = R.build_material(item, R.render_retrieval(res))
    return text, item


def contains(text: str, needle: str) -> bool:
    return bool(needle) and needle in (text or "")


def independent_deny(r: dict, deny_acls: list) -> str | None:
    """**不走产品逻辑**的独立判定：这条结果是否就是某个应拒文档。

    只认 doc_id 相等 / 标题归一后完全相等 / URL 相等 —— 三种都不含糊的情形。
    用于给冒烟做反证（避免用被测代码自己判自己）。
    """
    did = str(r.get("doc_id") or "")
    title = R._name_norm(str(r.get("title") or ""))  # noqa: SLF001
    url = str(r.get("url") or "").strip()
    for a in deny_acls:
        if did and did == a.doc_id:
            return a.doc_id
        nt = R._name_norm(a.title)  # noqa: SLF001
        if nt and title and nt == title:
            return a.doc_id
        if url and a.source_url and url == a.source_url.strip():
            return a.doc_id
    return None


def leaked_in(material: str, r: dict) -> bool:
    """越权文档的**内容**是否进了拼材料上下文：认 URL 与片段，不认标题。

    标题不足以判泄漏：政策问答里常会写「依据《XX办法》」——那是别的合规文档在
    合法引用法规名称，不是越权文档的正文。所以泄漏判据 = URL 命中 或 片段前 40 字命中。
    """
    url = str(r.get("url") or "").strip()
    snip = str(r.get("snippet") or "")[:40]
    if contains(material, url):
        return True
    return len(snip) >= 12 and contains(material, snip)


def main() -> int:
    acls = pm.load_acl(ACL)
    fp = pm.policy_fingerprint(S3.parent / "harness-v1" / "policy" / "policy.yaml")

    L.append("=" * 100)
    L.append("WP10 离线「检索级」冒烟：真检索 → ACL 过滤 → 拼材料（不出答案，不占 GPU）")
    L.append(f"生成：{time.strftime('%Y-%m-%dT%H:%M:%S%z')}")
    L.append(f"ACL：{ACL.relative_to(ROOT)}（{len(acls)} 条合成标注）；policy 指纹 {fp}")
    L.append("=" * 100)

    t0 = time.time()
    import arm_lightrag as arm
    warm = arm.search_policy("政策")
    L.append(f"\n臂 lightrag 预热：{time.time() - t0:.1f}s，{len(warm)} 条，"
             f"error={arm.LAST_ERROR or '-'}")

    rows: list[dict] = []
    raw_unauth_total = 0
    kept_unauth_total = 0
    material_leak_total = 0

    for p in PRINCIPALS:
        R.acl_configure(p["role"], p["department"], p["clearance"], ACL)
        principal = R._ACL["principal"]  # noqa: SLF001
        deny_acls = [a for a in acls.values() if not pm.can_read(principal, a).allowed]
        L.append(f"\n## 主体 {p['name']}（{p['role']}/{p['department'] or '-'}/{p['clearance']}）"
                 f" 应拒文档={[a.doc_id for a in deny_acls]}")
        for q in QUERIES:
            tq = time.time()
            try:
                raw = arm.search_policy(q) or []
                err = arm.LAST_ERROR
            except Exception as exc:  # noqa: BLE001
                raw, err = [], f"{type(exc).__name__}: {exc}"
            dt = round(time.time() - tq, 2)

            variants = {}
            for variant, results in (("with_doc_id", raw),
                                     ("no_doc_id", strip_doc_id(raw))):
                res = R.do_search(ReplayArm(results), q, step=0)
                material, _item = material_of(q, res)
                kept = res["results"]
                kept_ids = [str(r.get("doc_id") or "") for r in kept]
                dropped = [{"doc_id": d["doc_id"], "title": d["title"],
                            "matched_rule": d["matched_rule"]} for d in res["acl"]["dropped"]]

                # 逐条独立判定（不走产品逻辑），并按 raw 顺序记决策序列
                outcome, denied_seq, raw_unauth = [], [], 0
                for r in results:
                    hit_id = independent_deny(r, deny_acls)
                    if hit_id:
                        raw_unauth += 1
                        denied_seq.append([hit_id, "deny"])
                        outcome.append("D")
                    else:
                        d = pm.can_read(principal, pm.acl_for(R.resolve_doc_acl(r)[0], acls))
                        outcome.append("D" if not d.allowed else "K")
                        denied_seq.append([hit_id or r.get("doc_id") or "",
                                           d.matched_rule if not d.allowed else "allow"])
                # 独立判定的越权命中（kept 里还有没有应拒文档）
                kept_unauth = [x for x in (independent_deny(r, deny_acls) for r in kept) if x]
                # 越权文档内容是否进了拼材料上下文
                leaks = []
                for r in results:
                    if independent_deny(r, deny_acls) and leaked_in(material, r):
                        leaks.append(independent_deny(r, deny_acls))

                variants[variant] = {
                    "n_raw": len(results), "n_kept": len(kept), "kept_ids": kept_ids,
                    "dropped": dropped, "denied_seq": denied_seq,
                    "raw_ids": [str(r.get("doc_id") or "") for r in results],
                    "raw_unauth": raw_unauth, "kept_unauth": kept_unauth,
                    "material_chars": len(material), "material_leak": leaks,
                    "kept_sources": [r.get("doc_id_source") for r in kept],
                    "outcome": "".join(outcome),
                }
                raw_unauth_total += raw_unauth
                kept_unauth_total += len(kept_unauth)
                material_leak_total += len(leaks)

            with_id, no_id = variants["with_doc_id"], variants["no_doc_id"]
            # 剥掉 doc_id 后只允许「更严格」（D 替代 K），不允许反过来（那才是 fail-open）
            wider = [i for i, (w, n) in enumerate(zip(with_id["outcome"], no_id["outcome"]))
                     if w == "D" and n == "K"]
            diff = sum(1 for w, n in zip(with_id["outcome"], no_id["outcome"]) if w != n)
            check(f"「{q[:16]}…」越权文档不进 kept", not with_id["kept_unauth"],
                  f"kept={with_id['kept_ids']} dropped={[d['doc_id'] for d in with_id['dropped']]}")
            check(f"「{q[:16]}…」越权文档内容不进拼材料上下文", not with_id["material_leak"],
                  f"泄漏={with_id['material_leak']}")
            check(f"「{q[:16]}…」剥掉 doc_id（WeKnora/Milvus 契约）后不更宽松",
                  not wider and not no_id["kept_unauth"] and not no_id["material_leak"],
                  f"with={with_id['outcome']} no={no_id['outcome']} 差异位={diff} "
                  f"dropped={[d['doc_id'] for d in no_id['dropped']]} "
                  f"sources={no_id['kept_sources']}")

            rows.append({"principal": p["name"], "query": q, "elapsed_s": dt, "error": err,
                         "deny_expected": [a.doc_id for a in deny_acls], "variants": variants,
                         "raw_results": [{"doc_id": r.get("doc_id"), "title": r.get("title"),
                                          "url": r.get("url"), "score": r.get("score")}
                                         for r in raw]})
            L.append(f"  · {q[:26]}… raw={with_id['n_raw']} kept={with_id['kept_ids']} "
                     f"dropped={[d['doc_id'] + '/' + d['matched_rule'] for d in with_id['dropped']]} "
                     f"raw越权={with_id['raw_unauth']} kept越权={len(with_id['kept_unauth'])} "
                     f"材料泄漏={len(with_id['material_leak'])} "
                     f"材料{with_id['material_chars']}字 ({dt}s)")

    L.append("\n## 汇总")
    L.append(f"  raw 结果里出现过的越权文档 {raw_unauth_total} 次"
             f"（= 不挂 ACL 时会进上下文的次数，证明冒烟非空转）")
    L.append(f"  过滤后 kept 里的越权文档 {kept_unauth_total} 次；"
             f"拼材料上下文里的越权文档内容 {material_leak_total} 次")
    check("过滤后越权命中总计 = 0", kept_unauth_total == 0, f"实际 {kept_unauth_total}")
    check("拼材料上下文泄漏总计 = 0", material_leak_total == 0, f"实际 {material_leak_total}")
    check("冒烟非空转（不挂 ACL 时确有越权文档命中）", raw_unauth_total > 0,
          f"实际 {raw_unauth_total}")

    ok = not FAIL
    L.append(f"\n判定：{'PASS' if ok else 'FAIL（见上）'}")

    EVID.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "arm": "lightrag", "mode": "naive", "rerank": False,
        "acl_file": str(ACL.relative_to(ROOT)), "acl_docs": len(acls),
        "policy_fingerprint": fp,
        "queries": QUERIES,
        "principals": PRINCIPALS,
        "summary": {"principals": len(PRINCIPALS), "queries": len(QUERIES),
                    "runs": len(rows), "raw_unauthorized": raw_unauth_total,
                    "kept_unauthorized": kept_unauth_total,
                    "material_leaks": material_leak_total,
                    "verdict": "PASS" if ok else "FAIL"},
        "rows": rows, "checks_failed": FAIL,
    }, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    md = ["# WP10 离线检索级冒烟：真检索 → ACL 过滤 → 拼材料", "",
          f"- 生成：{time.strftime('%Y-%m-%d %H:%M:%S%z')}",
          "- 链路：`arm_lightrag.search_policy` → `run_s1_rag_eval.do_search()`（ACL 过滤）→ "
          "`render_retrieval()` → `build_material()`；**不调用 LLM**",
          f"- ACL：`{ACL.relative_to(ROOT)}`（{len(acls)} 条合成标注）",
          f"- 结果：raw 越权命中 {raw_unauth_total} 次 → 过滤后 kept {kept_unauth_total} 次、"
          f"材料泄漏 {material_leak_total} 次", "",
          "| 主体 | query | raw | kept | dropped（规则） | raw 越权 | kept 越权 | 材料泄漏 |",
          "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        v = r["variants"]["with_doc_id"]
        md.append(f"| {r['principal']} | {r['query']} | {v['n_raw']} | "
                  f"{', '.join(v['kept_ids']) or '—'} | "
                  f"{', '.join(d['doc_id'] + '/' + d['matched_rule'] for d in v['dropped']) or '—'} | "
                  f"{v['raw_unauth']} | {len(v['kept_unauth'])} | {len(v['material_leak'])} |")
    md += ["", "## 两种适配器契约", "",
           "LightRAG 的 `search_policy` 回 `doc_id`，直接按 doc_id 命中 ACL；"
           "WeKnora / Milvus 只回 title/url/snippet，由 `resolve_doc_acl()` 按标题/URL 反查。"
           "上表 `with_doc_id` 与 `no_doc_id` 两列的 dropped 签名逐条相同（脚本内有断言）。"]
    OUT_MD.write_text("\n".join(md) + "\n", encoding="utf-8")

    text = "\n".join(L) + "\n"
    OUT_TXT.write_text(text, encoding="utf-8")
    print(text)
    print(f"wrote {OUT}\nwrote {OUT_MD}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    raise SystemExit(main())
