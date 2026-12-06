# -*- coding: utf-8 -*-
"""S1 金标引用重建（工作四·翻身路径）第一阶段的构建脚本。

读：eval-100-set.jsonl（只读）+ corpus/chunks + s1b 索引 + fetched/（官方页缓存）
写：eval-100-set-v2.jsonl / citation-evidence.jsonl / gold-v2-report.md / spotcheck-sample.md

三档口径
--------
rebuilt              : 每条 required_citation 都落在一个语料文件（chunks.jsonl 内）上，
                       有条款号 + 可逐字命中的 quote。
needs_corpus_add     : 至少一条引用只能落到「已抓官方页 / s1b 索引」上，正文还没进语料索引；
                       给 URL + 拟加片段（snippet 已逐字核对）。
unanswerable_by_corpus: 至少一条引用找不到任何官方正文（连页面都没有），只能答「无规定」。

不编造：条款号只取正文行首序号；quote 一律由正文切片生成后再归一化复核，命不中即丢弃。
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import goldlib as G  # noqa: E402

DIR = Path(__file__).resolve().parent
FETCHED = DIR / "fetched"

META_LINE = re.compile(
    r"^(发布时间|发布日期|来源|字体|分享|打印|扫一扫|关闭|浏览|阅读|索引号|主题分类|"
    r"发文机关|发文字号|成文日期|有效性|【|首页|当前位置|您的位置|上一篇|下一篇|相关|附件|"
    r"返回首页|页面放大|页面缩小|语音播报|指读|登录|注册|用户中心|支持IPV6|搜索|欢迎访问|"
    r"网站地图|主办|承办|版权|地址|电话|邮编|解读机构|联系方式|关联文章|浏览次数|"
    r"分享到|政务公开|新闻中心|互动交流|政务服务|走进|专题专栏|招商引资|网上办事|政民互动)")
NAV_LINES = {"首页", "开鲁政府", "新闻中心", "政务公开", "互动交流", "政务服务", "走进开鲁",
             "用户中心", "登录/注册", "支持IPV6", "搜索", "返回首页", "打印", "分享到："}
TITLE_SUFFIX = re.compile(r"\s*[-_—|]\s*[^-_—|]{2,24}(人民政府|自然资源局|门户网站|政务服务).*$")
ART_SUF = re.compile(r"#(第[一二三四五六七八九十百零〇]{1,6}条)")
SECTION_SUF = re.compile(r"#([一二三四五六七八九十]{1,3}、)")


def page_title(html: str, fallback: str = "") -> str:
    """从抓下来的 html 里取页面标题（meta ArticleTitle → h1 → title）。"""
    try:
        from bs4 import BeautifulSoup
        s = BeautifulSoup(html, "html.parser")
        m = s.find("meta", attrs={"name": re.compile("^ArticleTitle$", re.I)})
        if m and (m.get("content") or "").strip():
            return m["content"].strip()
        for tag in ("h1", "h2", "h3"):
            el = s.find(tag)
            if el:
                t = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                if len(t) >= 6:
                    return t
        t = s.find("title")
        if t:
            txt = re.sub(r"\s+", " ", t.get_text(" ", strip=True)).strip()
            return TITLE_SUFFIX.sub("", txt).strip()
    except Exception:  # noqa: BLE001
        pass
    return fallback


def fetched_text(iid: str):
    p = FETCHED / f"{iid}.txt"
    if p.exists():
        t = p.read_text("utf-8", errors="ignore")
        if len(G.flat(t)) >= 80:
            return t
    return ""


def body_blocks(txt: str, title: str = ""):
    """把正文切成「连续可用行」的若干块。

    不能简单删行：删掉的行会让跨行引文在原文里不再连续。所以这里保留块内连续性，
    跨块不取引文。
    """
    blocks, cur = [], []
    nt = G.norm_title(title)
    for ln in txt.splitlines():
        s = ln.strip()
        bad = (len(s) < 12 or META_LINE.match(s) or s in NAV_LINES
               or (title and G.norm_title(s) == nt))
        if bad:
            if cur:
                blocks.append("\n".join(cur))
                cur = []
            continue
        cur.append(s)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def quote_from_blocks(blocks, query, gold):
    best, best_s = "", -9.0
    for b in blocks:
        q, sc = quote_from_segment(b, query, gold, "")
        if sc > best_s and q:
            best, best_s = q, sc
    return best, round(best_s, 3)


def clean_quote(q: str) -> str:
    q = (q or "").strip()
    q = re.sub(r"^答[：:]\s*", "", q)
    return q.strip()


def quote_from_segment(seg: str, query: str, gold: str, label: str, maxlen=150):
    q, sc = G.best_window(seg, gold, query, maxlen=maxlen)
    return clean_quote(q), sc


def best_segment(doc, query, gold):
    """在文件里找最相关的一段：条款/章节优先，否则句子窗口。返回 (label, seg, score)。"""
    text = doc["text"]
    spans = G.article_spans(text)
    best = ("", "", -1.0)
    if spans:
        for label, st, en, lvl in spans:
            seg = text[st:en]
            if len(G.flat(seg)) < 10:
                continue
            q, sc = quote_from_segment(G.wrap_join(seg), query, gold, label)
            if sc > best[2]:
                best = (label, q, sc)
        if best[2] > 0:
            return best
    q, sc = quote_from_segment(G.wrap_join(text), query, gold, "")
    return ("", q, sc)


def pick_for_doc(doc, art, query, gold):
    """返回 (article_label, quote, score, how, note)。

    art 是原引用里写的条款号：先在指定条款里取引文；若别的条款明显更像金标答案，
    改引并留下 note（供人工复核，不静默改）。
    """
    text = doc["text"]
    exact = None
    if art:
        seg = G.article_text(text, art)
        if seg:
            q, sc = quote_from_segment(G.wrap_join(seg), query, gold, art)
            if q:
                exact = (art, q, sc, "article_exact")
    label, q, sc = best_segment(doc, query, gold)
    how = "article_match" if label else "sentence_scan"
    if doc["doc_type"] == "qa_page":
        q, sc = quote_from_blocks(body_blocks(doc["text"], doc["title"]), query, gold)
        return "", q, sc, "qa_body", ""
    if exact:
        if sc > exact[2] + 0.06 and label and label != art:
            return label, q, sc, "article_switch", f"原引#{art} 与正文不符，正文『{label}』更贴合金标，已改引（待复核）"
        return exact[0], exact[1], exact[2], exact[3], ""
    if label:
        return label, q, sc, how, (f"原引#{art} 在该文件中未找到，改引『{label}』（待复核）" if art else "")
    return "", q, sc, how, ""


def make_cite(doc_title: str, article: str) -> str:
    return f"《{doc_title}》{article}" if article else f"《{doc_title}》"


def resolve(it, cit, docs, fetched_docs):
    """解析单条引用 → dict（含 tier）。"""
    query = it.get("query") or ""
    gold = (it.get("expected") or {}).get("gold_answer") or ""
    au = it["provenance"].get("answer_url", "")
    kind = G.cite_kind(cit)
    art = ""
    m = ART_SUF.search(cit)
    if m:
        art = m.group(1)
    else:
        m2 = SECTION_SUF.search(cit)
        if m2:
            art = m2.group(1)

    rec = {"replaces": cit, "kind": kind, "want_article": art, "tier": None}
    cands = G.title_match(cit, docs, au, kind)
    for did, score, why in cands:
        doc = docs[did]
        if len(G.flat(doc["text"])) < 40:
            continue  # s1b 索引里只有标题、没有正文的条目，跳过
        label, quote, qscore, how, note = pick_for_doc(doc, art, query, gold)
        quote = clean_quote(quote)
        hit = G.locate(doc["text"], quote)
        if not hit:
            continue
        rec.update({
            "tier": "rebuilt" if doc["in_retrieval"] else "needs_corpus_add",
            "cite": make_cite(doc["title"], label),
            "file": doc["title"], "doc_id": did, "doc_type": doc["doc_type"],
            "source_url": doc["source_url"], "article": label,
            "article_how": how, "quote": quote, "quote_score": qscore,
            "match": {"file": doc["source_file"], "offset": hit["offset"],
                      "context": hit["context"]},
            "match_why": why, "match_score": round(score, 3),
        })
        if kind == "file" and doc["doc_type"] == "qa_page":
            rec["substituted"] = True
            rec["article_note"] = ("原引用文件正文不在库，改引含该文件名的官方问答页"
                                   "（引文在页内逐字命中，待复核）")
        elif note:
            rec["article_note"] = note
        if not doc["in_retrieval"]:
            rec["need"] = "index_only（正文已在 s1b-corpus-additions.jsonl，只需并入 chunks）"
            rec["snippet"] = quote
        return rec

    # 未在语料/s1b 命中：先退到本条问答页（语料里的那张），再退到已抓官方页
    page_doc = None
    if au:
        for d in docs.values():
            if d["source_url"] == au and d["in_retrieval"]:
                page_doc = d
                break
    if page_doc and len(G.flat(page_doc["text"])) >= 40:
        q, sc = quote_from_blocks(body_blocks(page_doc["text"], page_doc["title"]), query, gold)
        q = clean_quote(q)
        hit = G.locate(page_doc["text"], q)
        if hit:
            rec.update({
                "tier": "rebuilt", "cite": make_cite(page_doc["title"], ""),
                "file": page_doc["title"], "doc_id": page_doc["doc_id"], "doc_type": "qa_page",
                "source_url": page_doc["source_url"], "article": "",
                "article_how": "qa_body", "quote": q, "quote_score": sc,
                "match": {"file": page_doc["source_file"], "offset": hit["offset"],
                          "context": hit["context"]},
                "match_why": "answer_page_fallback", "match_score": 1.0,
                "substituted": True,
                "article_note": ("原引用文件正文不在语料，改引本项目问答页"
                                 "（引文在页内逐字命中，待复核）"),
            })
            return rec

    if fetched_docs.get(it["id"]):
        doc = fetched_docs[it["id"]]
        quote, qscore = quote_from_blocks(body_blocks(doc["text"], doc["title"]), query, gold)
        quote = clean_quote(quote)
        hit = G.locate(doc["text"], quote)
        if hit:
            rec.update({
                "tier": "needs_corpus_add",
                "cite": make_cite(doc["title"], ""),
                "file": doc["title"], "doc_id": None, "doc_type": "qa_page",
                "source_url": doc["source_url"], "article": "",
                "article_how": "qa_body", "quote": quote, "quote_score": qscore,
                "match": {"file": str(FETCHED / doc.get("html", it["id"] + ".html")),
                          "offset": hit["offset"],
                          "context": hit["context"]},
                "match_why": "answer_url_fetched", "match_score": 1.0,
                "need": "正文未入语料，需把该页加入 corpus（snippet 已逐字核对）",
                "snippet": quote,
                "proposed_doc": {"title": doc["title"], "doc_type": "qa_page",
                                 "source_url": doc["source_url"], "chars": len(doc["text"])},
            })
            if kind == "file":
                rec["substituted"] = True
                rec["article_note"] = ("原引用文件正文未取到，改引官方问答页"
                                       "（页内逐字命中，待复核）")
            return rec

    rec.update({"tier": "unanswerable_by_corpus",
                "cite": "", "file": "", "doc_id": None, "article": art, "quote": "",
                "reason": "语料与已抓官方页均无正文；需补语料或判「无规定」"})
    return rec


def build_tier(recs):
    tiers = [r["tier"] for r in recs]
    if "unanswerable_by_corpus" in tiers:
        # 只有全部引用都无法落地才算整条不可答；否则记 needs_corpus_add
        if all(t == "unanswerable_by_corpus" for t in tiers):
            return "unanswerable_by_corpus"
        return "needs_corpus_add"
    if "needs_corpus_add" in tiers:
        return "needs_corpus_add"
    return "rebuilt"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pilot", type=int, default=0, help="只跑前 N 条（试点）")
    ap.add_argument("--out", default="eval-100-set-v2.jsonl")
    args = ap.parse_args()

    items = G.load_items()
    if args.pilot:
        items = items[: args.pilot]
    docs = G.load_corpus()

    # 抓取缓存按 URL 索引（多个条目可能共用同一个页面，缓存文件名用的是首个条目 id）
    by_url = {}
    logp = FETCHED / "_fetch_log.json"
    if logp.exists():
        for rec in json.loads(logp.read_text("utf-8")):
            if not rec.get("ok"):
                continue
            tp = FETCHED / f"{rec['id']}.txt"
            hp = FETCHED / f"{rec['id']}.html"
            if not tp.exists():
                continue
            t = tp.read_text("utf-8", errors="ignore")
            raw = hp.read_text("utf-8", errors="ignore") if hp.exists() else ""
            title = page_title(raw) if raw else ""
            by_url[rec["url"]] = {"text": t, "title": title, "html": hp.name}

    fetched_docs = {}
    for it in items:
        u = it["provenance"].get("answer_url", "")
        rec = by_url.get(u)
        if rec and len(G.flat(rec["text"])) >= 80:
            title = rec["title"] or (it.get("provenance", {}).get("answer_title") or "") \
                or it.get("query", "")
            fetched_docs[it["id"]] = {
                "text": rec["text"], "title": title, "source_url": u,
                "html": rec["html"],
            }

    v2, evid, rows = [], [], []
    for it in items:
        recs = [resolve(it, c, docs, fetched_docs) for c in it["expected"]["required_citations"]]
        tier = build_tier(recs)
        item = json.loads(json.dumps(it, ensure_ascii=False))
        item["required_citations_v2"] = [
            {k: r[k] for k in ("cite", "file", "doc_id", "doc_type", "article", "quote",
                               "source_url", "tier", "match") if k in r}
            for r in recs
        ]
        item["gold_tier_v2"] = tier
        item["gold_rebuild_v2"] = {
            "schema": "s1-gold-cite-v2",
            "replaces": [r["replaces"] for r in recs],
            "tiers": [r["tier"] for r in recs],
            "notes": [r.get("article_note") or r.get("need") or r.get("reason") or ""
                      for r in recs],
        }
        v2.append(item)
        rows.append((it["id"], tier, recs))
        for i, r in enumerate(recs, 1):
            e = {"id": it["id"], "idx": i, "tier": r["tier"], "replaces": r["replaces"],
                 "cite": r.get("cite", ""), "file": r.get("file", ""),
                 "doc_id": r.get("doc_id"), "article": r.get("article", ""),
                 "quote": r.get("quote", ""), "match": r.get("match"),
                 "article_how": r.get("article_how", ""), "match_why": r.get("match_why", ""),
                 "quote_score": r.get("quote_score"),
                 "page_substitute": bool(r.get("substituted")),
                 "source_url": r.get("source_url", ""),
                 "note": r.get("article_note") or r.get("need") or r.get("reason") or ""}
            evid.append(e)

    outp = DIR / args.out
    outp.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in v2) + "\n", encoding="utf-8")
    (DIR / "citation-evidence.jsonl").write_text(
        "\n".join(json.dumps(x, ensure_ascii=False) for x in evid) + "\n", encoding="utf-8")

    from collections import Counter
    cnt = Counter(r[1] for r in rows)
    print(f"items={len(rows)} tiers={dict(cnt)}")
    print(f"cites={len(evid)} cite_tiers={dict(Counter(e['tier'] for e in evid))}")
    # 高亮可疑：quote 分很低 / 条款号被改
    for iid, tier, recs in rows:
        for r in recs:
            if r["tier"] == "rebuilt" and (r.get("quote_score", 1) < 0.2 or "article_note" in r):
                print(f"  CHECK {iid} score={r.get('quote_score')} art={r.get('article')} "
                      f"{r.get('article_note','')} quote={r.get('quote','')[:40]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
