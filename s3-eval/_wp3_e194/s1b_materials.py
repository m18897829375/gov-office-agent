# -*- coding: utf-8 -*-
"""S1b 材料补齐：把 48 条「无材料」条目的官方依据材料接上，并把引用升级为「文件#条款」。

口径
----
1. **48 条** = 原 53 条（`s1-real-0001..0053`）里没有 `input.documents` 的条目
   （`S1-TOPUP-REPORT.md` §7.1 记的「与 v1 中 48/53 条形态一致」）。
2. **材料** = 该条答案所依据的**官方文件**：优先取 `_cache/s1kb/corpus.jsonl` 里
   已有的法规（只读复用，`source_url` 即官方发布页），其次取缓存页里的
   **自身问答页**（政府/部门官网），最后才上网找新页（写
   `_wp3_e194/index/s1b-corpus-additions.jsonl`）。
3. **升级为「文件#条款」** = 在法规全文中定位到条文，且（a）引用里已给条号时该条号
   在全文里逐字存在，（b）没给条号时用 query 关键词与条文做重叠打分取最高分条，
   并把命中条文原文作为证据落盘（`evidence`）。**自动定位的条目单独标记**，
   供人工复核。
4. 只写 `_wp3_e194/`；`_cache/s1kb/` 只读。

    python _wp3_e194/s1b_materials.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path

S3 = Path(__file__).resolve().parents[1]
KB = S3 / "_cache" / "s1kb"
OUT = S3 / "_wp3_e194"
IDX = OUT / "index"

EVAL = S3 / "s1-eval-set-v1.jsonl"
CORPUS = KB / "corpus.jsonl"

ART = re.compile(r"第[一二三四五六七八九十百零〇0-9]+条")
DOCNO = re.compile(r"[（(]?[〔\[【]\s*(19|20)\d{2}\s*[〕\]】]\s*\d+\s*号[）)]?")
PAREN = re.compile(r"[（(][^）)]*[）)]")
PUNCT = re.compile(r"[^\u4e00-\u9fff0-9A-Za-z]+")
STOP = set("的了吗呢吧啊和与及或在是对有能否可以如何什么怎样怎么哪些需要多少")
# 引用里常见但与「文件」无关的尾巴
TAIL = re.compile(r"#.*$")


def norm(s: str) -> str:
    return PUNCT.sub("", s or "")


def doc_key(title: str) -> str:
    """标题归一：去文号、去括号内容、去标点、去书名号。"""
    t = TAIL.sub("", title or "")
    t = DOCNO.sub("", t)
    t = PAREN.sub("", t)
    t = t.replace("〈", "").replace("〉", "").replace("《", "").replace("》", "")
    return norm(t)


SUFFIX = ("指导意见", "实施意见", "通知", "办法", "规定", "方案", "决定", "公告",
          "通则", "细则", "条例", "法")


def core_key(title: str) -> str:
    """更粗的键：去文号/括号后，再砍掉文种后缀与省级前缀，用于跨标题变体匹配。"""
    k = doc_key(title)
    for suf in SUFFIX:
        if k.endswith(suf) and len(k) > len(suf) + 4:
            k = k[: -len(suf)]
            break
    for pre in ("湖北省", "湖北省人民政府", "荆州市", "临沂市", "兰陵县", "河源市"):
        if k.startswith(pre) and len(k) > len(pre) + 4:
            k = k[len(pre):]
            break
    return k


def load(p: Path) -> list[dict]:
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def articles(text: str) -> list[tuple[str, str]]:
    parts = ART.split(text)
    nums = ART.findall(text)
    return [(n, (n + seg).strip()) for n, seg in zip(nums, parts[1:])]


def kw_tokens(s: str) -> list[str]:
    """粗分词：按标点切 + 2–6 字滑窗里的实体（这里用标点切分后的片段足够）。"""
    out = []
    for seg in re.split(r"[\s，。、；：？！“”‘’（）()《》〈〉【】\[\],.;:!?\"'\-—…·|/\\]+", s or ""):
        seg = seg.strip()
        if len(seg) >= 2:
            out.append(seg)
    return out


def bigrams(s: str) -> set[str]:
    n = norm(s)
    return {n[i:i + 2] for i in range(len(n) - 1)}


def best_article(art_list: list[tuple[str, str]], query: str, cite: str,
                 gold: str = "") -> tuple[str, str, float]:
    """返回 (条号, 条文, 分数)。

    - 引用里给了 `#第X条` 且该条存在 -> 直接用（分数 1.0）。
    - 否则用「gold_answer 与条文的字符二元覆盖 + query 短语命中」打分，最高分需
      ≥ THRESH 才认（宁可停在文件级，也不硬指错条）。
    """
    THRESH = 0.06
    m = re.search(r"#\s*(第[一二三四五六七八九十百零〇0-9]+条)", cite or "")
    if m:
        want = m.group(1)
        for num, seg in art_list:
            if num == want:
                return num, seg, 1.0
        return want, "", 0.0
    gb = bigrams(gold)
    q_toks = [t for t in kw_tokens(query) if t not in STOP and len(t) >= 2]
    best = ("", "", 0.0)
    for num, seg in art_list:
        cov = len(gb & bigrams(seg)) / len(gb) if gb else 0.0
        bonus = 0.01 * sum(1 for t in q_toks if t in seg)
        s = cov + bonus
        if s > best[2]:
            best = (num, seg, s)
    if best[2] < THRESH:
        return "", "", round(best[2], 4)
    return best[0], best[1], round(best[2], 4)


def build_index(corpus: list[dict]) -> tuple[dict, dict, dict]:
    by_key, by_core, by_docid = {}, {}, {}
    for d in corpus:
        by_docid[d["doc_id"]] = d
        by_key.setdefault(doc_key(d["title"]), d["doc_id"])
        ck = core_key(d["title"])
        if ck:
            by_core.setdefault(ck, d["doc_id"])
    return by_key, by_core, by_docid


def match_doc(cite: str, by_key: dict, by_core: dict, corpus: list[dict]) -> str:
    """把一条引用（可能带 #第X条）对上 corpus doc_id；对不上返回 ""。"""
    k = doc_key(cite)
    if not k:
        return ""
    if k in by_key:
        return by_key[k]
    # 子串匹配（引用常带「（无锡市）」等后缀、或写成简称）
    best, best_len = "", 0
    for key, did in by_key.items():
        if len(key) < 6:
            continue
        if k in key or key in k:
            l = min(len(key), len(k))
            if l > best_len:
                best, best_len = did, l
    if best:
        return best
    # 文种后缀/省级前缀变体：散文键再试一次（意见 vs 指导意见、省民政厅 vs 湖北省民政厅）
    ck = core_key(cite)
    if len(ck) >= 8:
        if ck in by_core:
            return by_core[ck]
        for key, did in by_core.items():
            if len(key) >= 8 and (ck in key or key in ck):
                return did
    return ""


def main() -> int:
    IDX.mkdir(parents=True, exist_ok=True)
    corpus = load(CORPUS)
    by_key, by_core, by_docid = build_index(corpus)
    evals = load(EVAL)
    rows = []

    for it in evals:
        if not it["id"].startswith("s1-real-"):
            continue
        num = int(it["id"].rsplit("-", 1)[1])
        if num > 53:
            continue                       # 只做原 53 条
        if (it.get("input") or {}).get("documents"):
            continue                       # 已经有材料的 5 条不在范围
        exp = it.get("expected") or {}
        req = [str(x) for x in (exp.get("required_citations") or [])]
        prov = it.get("provenance") or {}
        self_url = prov.get("answer_url") or prov.get("question_url") or ""

        # 自身问答页（语料里 doc_type=qa，source_url 与 provenance 对应）
        qa_doc = ""
        for d in corpus:
            if d.get("doc_type") != "regulation" and norm(d.get("source_url")) == norm(self_url):
                qa_doc = d["doc_id"]
                break

        mats, ups, missing = [], [], []
        for r in req:
            did = match_doc(r, by_key, by_core, corpus)
            if not did:
                missing.append(r)
                continue
            d = by_docid[did]
            art_num, art_text, score = ("", "", 0.0)
            if d.get("doc_type") == "regulation":
                arts = articles(d["text"])
                art_num, art_text, score = best_article(
                    arts, it["query"], r, exp.get("gold_answer") or "")
            ok_art = bool(art_num) and bool(art_text)
            ups.append({
                "from": r,
                "to": f"{d['title']}#{art_num}" if ok_art else d["title"],
                "doc_id": did, "article": art_num,
                "method": "cite_has_article" if re.search(r"#\s*第", r or "") else "auto_locate",
                "score": round(score, 2),
                "evidence": art_text[:200],
            })
            mats.append({"doc_id": did, "title": d["title"],
                         "source_url": d.get("source_url", ""),
                         "doc_type": d.get("doc_type", ""),
                         "official": bool(d.get("source_url"))})

        if qa_doc:
            d = by_docid[qa_doc]
            mats.append({"doc_id": qa_doc, "title": d["title"],
                         "source_url": d.get("source_url", ""),
                         "doc_type": d.get("doc_type", ""), "official": True})

        upgraded = [u for u in ups if "#" in u["to"]]
        rows.append({
            "id": it["id"], "query": it["query"],
            "sub_scenario": it.get("sub_scenario"),
            "required_citations": req,
            "materials": mats,
            "upgrades": ups,
            "unmatched_citations": missing,
            "n_materials": len(mats),
            "n_upgraded": len(upgraded),
            "has_qa_page": bool(qa_doc),
            "status": ("补齐+文件#条款" if upgraded else
                       "补齐（文件级）" if mats else "未补齐"),
        })

    (IDX / "s1b-materials.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    # ---- 合入本轮上网找到的官方页（_wp3_e194/index/s1b-web-finds.json） ----
    wf = IDX / "s1b-web-finds.json"
    web = json.loads(wf.read_text(encoding="utf-8")) if wf.exists() else {"finds": []}
    by_id = {r["id"]: r for r in rows}
    additions = []
    for f in web.get("finds", []):
        additions.append({
            "doc_id": f["id"], "title": f["title"], "source_url": f["source_url"],
            "publisher": f.get("publisher", ""), "doc_type": "regulation",
            "article": f.get("article", ""), "verified": bool(f.get("verified")),
            "note": f.get("note", ""),
            "evidence": f.get("article_text", ""),
            "raw_text_chars": len(f.get("article_text") or ""),
        })
        for eid in f["entries"]:
            r = by_id.get(eid)
            if not r:
                continue
            r["materials"].append({
                "doc_id": f["id"], "title": f["title"],
                "source_url": f["source_url"], "doc_type": "regulation",
                "official": True, "new_this_round": True,
            })
            if f.get("verified") and f.get("article"):
                r["upgrades"].append({
                    "from": f"{f['title']}",
                    "to": f"{f['title']}#{f['article']}",
                    "doc_id": f["id"], "article": f["article"],
                    "method": "web_verified", "score": 1.0,
                    "evidence": (f.get("article_text") or "")[:200],
                })
            r["new_materials"] = sum(1 for m in r["materials"] if m.get("new_this_round"))
    for r in rows:
        r["n_materials"] = len(r["materials"])
        r["n_upgraded"] = sum(1 for u in r["upgrades"] if "#" in u["to"])
        r["status"] = ("补齐+文件#条款" if r["n_upgraded"] else
                       "补齐（文件级）" if r["n_materials"] else "未补齐")
    (IDX / "s1b-corpus-additions.jsonl").write_text(
        "\n".join(json.dumps(a, ensure_ascii=False) for a in additions) + "\n",
        encoding="utf-8")
    (IDX / "s1b-materials.jsonl").write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    n = len(rows)
    n_mat = sum(1 for r in rows if r["n_materials"])
    n_up = sum(1 for r in rows if r["n_upgraded"])
    n_cite = sum(r["n_upgraded"] for r in rows)
    print(f"条目 {n}：有材料 {n_mat} / 升级为文件#条款 {n_up} 条（共 {n_cite} 条引用升级）")
    for r in rows:
        print(f"  {r['id']} {r['status']:14s} mats={r['n_materials']} "
              f"up={r['n_upgraded']} miss={len(r['unmatched_citations'])} "
              f"{r['query'][:26]}")
    miss = sorted({m for r in rows for m in r["unmatched_citations"]})
    print(f"\n对不上语料的引用 {len(miss)} 条：")
    for m in miss:
        print("  -", m)
    return 0


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
