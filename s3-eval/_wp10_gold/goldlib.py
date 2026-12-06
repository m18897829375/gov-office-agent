# -*- coding: utf-8 -*-
"""S1 金标引用重建：公共库（只读既有数据，产物写在 _wp10_gold/）。

核心口径
--------
1. 归一化 = 去掉所有空白（含全角空格/NBSP）。quote 与文件正文都按此归一后比对。
2. 条款号只从正文的「行首序号」提取（第X条 / 一、 / （一）），不在正文里瞎猜。
3. 任何写进 v2 的 quote 都必须能在指定文件的正文里按归一化逐字命中；
   命不中的一律不写（进 dropped 或 needs_corpus_add）。
"""
import json
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

DIR = Path(__file__).resolve().parent
S3 = DIR.parent
ITEMS = S3 / "_wp7_e198" / "eval-100" / "eval-100-set.jsonl"
CORPUS = S3 / "_cache" / "s1kb" / "corpus.jsonl"
CHUNKS = S3 / "_cache" / "s1kb" / "chunks.jsonl"
S1B_ADD = S3 / "_wp3_e194" / "index" / "s1b-corpus-additions.jsonl"
S1B_MAT = S3 / "_wp3_e194" / "index" / "s1b-materials.jsonl"
S1B_WEB = S3 / "_wp3_e194" / "index" / "s1b-web-finds.json"
MATERIALS = S3 / "_wp7_e198" / "eval-100" / "materials.jsonl"

WS = re.compile(r"[\s\u00a0\u3000\u200b\ufeff]+")
ART_LINE = re.compile(r"^第([一二三四五六七八九十百零〇]{1,6})条")
SEC_LINE = re.compile(r"^[一二三四五六七八九十]{1,3}、")
SUB_LINE = re.compile(r"^（[一二三四五六七八九十]{1,3}）")
SENT_END = re.compile(r"[。；！？]")

# 引用串里常见、但不属于文件名的尾巴（在归一化之前先剥掉）
TAIL_NOISE = [
    r"（[^）]{0,30}号）", r"\([^)]{0,30}号\)", r"（第\d+号）", r"（国务院令第\d+号）",
    r"（[^）]{0,20}令第\d+号）", r"（GB[\d\-—]+）", r"（CJJ[\d\-—]+）",
    r"（[^）]{0,12}年版）", r"（[^）]{0,20}修正）", r"（[^）]{0,8}市）", r"（[^）]{0,8}省）",
]
BARE_NOISE = [r"#第[一二三四五六七八九十百零〇]+条", r"《", r"》"]
WENHAO = re.compile(r"[\u4e00-\u9fa5]{2,8}[〔\[［]\d{4}[〕\]］]\s*\d{1,5}\s*号")
BOOK = re.compile(r"《([^》]{1,80})》")


def flat(s: str) -> str:
    """去空白归一化（比对基准）。"""
    return WS.sub("", s or "")


def norm_title(s: str) -> str:
    """标题归一：去空白 + 去书名号 + 去标点，用于标题匹配。"""
    s = BOOK.sub(r"\1", s or "")
    s = unicodedata.normalize("NFKC", s)
    return re.sub(r"[\s\u00a0\u3000《》〈〉（）()〔〕\[\]【】，。、；：·\-—_/]+", "", s)


def load_items():
    return [json.loads(l) for l in ITEMS.read_text("utf-8").splitlines() if l.strip()]


def load_corpus():
    """返回 {doc_id: doc}，doc['src'] in {corpus, s1b_add}；doc['in_retrieval'] 表示在 chunks.jsonl 里。"""
    docs = {}
    for line in CORPUS.read_text("utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        docs[d["doc_id"]] = {
            "doc_id": d["doc_id"], "title": d["title"], "source_url": d["source_url"],
            "doc_type": d["doc_type"], "text": d["text"], "src": "corpus",
            "in_retrieval": True, "site": d.get("site", ""), "source_file": str(CORPUS),
        }
    if S1B_ADD.exists():
        for line in S1B_ADD.read_text("utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            ev = d.get("evidence") or ""
            art = d.get("article") or ""
            if ev and art and ev.lstrip().startswith(art):
                txt = ev            # evidence 已含条号，别重复
            elif ev:
                txt = (art + " " + ev).strip()
            else:
                txt = art
            docs[d["doc_id"]] = {
                "doc_id": d["doc_id"], "title": d["title"], "source_url": d.get("source_url", ""),
                "doc_type": d.get("doc_type", "regulation"),
                "text": txt,
                "src": "s1b_add", "in_retrieval": False,
                "site": d.get("publisher", ""), "source_file": str(S1B_ADD),
            }
    return docs


def load_materials():
    """_wp7_e198/eval-100/materials.jsonl（若存在）：上一轮给 100 条配的材料。"""
    out = {}
    if MATERIALS.exists():
        for line in MATERIALS.read_text("utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            out[d.get("id")] = d
    return out


def load_s1b_materials():
    out = {}
    for line in S1B_MAT.read_text("utf-8").splitlines():
        if not line.strip():
            continue
        d = json.loads(line)
        out[d["id"]] = d
    return out


# ---------------------------------------------------------------- 条款解析
HEAD_START = re.compile(r"^(第[一二三四五六七八九十百零〇]{1,6}条|[一二三四五六七八九十]{1,3}、|（[一二三四五六七八九十]{1,3}）|\d+(\.\d+)*[、.．\s])")


def wrap_join(text: str) -> str:
    """把 PDF/网页硬换行接回去（只删换行，不增删字符）。

    因为 flat() 本来就去空白，所以 flat(wrap_join(t)) == flat(t)：
    用 wrap_join 后的文本挑引文，仍然能在原文本里逐字命中。
    """
    out = []
    for ln in text.splitlines():
        s = ln.rstrip()
        if not out:
            out.append(s)
            continue
        prev = out[-1]
        if (prev and not prev.endswith(("。", "；", "！", "？", "：", "、", "”", "』"))
                and not HEAD_START.match(s)
                and len(prev) >= 12):
            out[-1] = prev + s
        else:
            out.append(s)
    return "\n".join(out)


LVL_RANK = {"article": 0, "section": 1, "sub": 2}


def article_spans(text: str):
    """返回 [(label, start, end, level)]：正文行首的条款/小标题区间。

    label 带上小标题原文（「二、切实做好高龄津贴资金发放」「（三）审批」），
    这样条款号可以直接引用，不必只写「（三）」。level: article/section/sub。
    """
    lines = text.splitlines(keepends=True)
    pos, marks = 0, []
    for ln in lines:
        body = ln.lstrip()
        m = ART_LINE.match(body)
        if m:
            marks.append((f"第{m.group(1)}条", pos, "article"))
        elif SEC_LINE.match(body):
            marks.append((_head_label(body), pos, "section"))
        elif SUB_LINE.match(body):
            marks.append((_head_label(body), pos, "sub"))
        pos += len(ln)
    spans = []
    for i, (label, st, lvl) in enumerate(marks):
        end = len(text)
        for label2, st2, lvl2 in marks[i + 1:]:
            if LVL_RANK[lvl2] <= LVL_RANK[lvl]:
                end = st2
                break
        spans.append((label, st, end, lvl))
    return spans


def _head_label(body: str, maxlen: int = 26) -> str:
    """小标题 label：取行首到第一个句号（或前 maxlen 字）。"""
    s = body.strip()
    cut = len(s)
    for ch in ("。", "\n"):
        i = s.find(ch)
        if i > 0:
            cut = min(cut, i)
    s = s[:cut].strip()
    return s[:maxlen]


def article_text(text: str, label: str):
    """取某个条款/小标题的正文（含序号行，到下一个同级序号前）。找不到返回 None。"""
    spans = article_spans(text)
    for lb, st, en, lvl in spans:
        if lb == label:
            return text[st:en]
    for lb, st, en, lvl in spans:
        if lb.startswith(label):
            return text[st:en]
    return None


def find_article_by_num(text: str, num_cn: str):
    return article_text(text, f"第{num_cn}条")


# ---------------------------------------------------------------- 句子/引文
def split_keep(s: str):
    """按句末标点/换行切句，保留标点。"""
    out, buf = [], ""
    for ch in s:
        buf += ch
        if ch in "。；！？\n":
            out.append(buf)
            buf = ""
    if buf:
        out.append(buf)
    return out


def is_question(s: str) -> bool:
    t = s.strip()
    return t.startswith(("问：", "问:", "Q：", "Q:")) or t.endswith(("？", "?"))


def split_spans(s: str):
    """按句末标点/换行切句，保留标点，并给出每句在原文里的 (start, end) 偏移。"""
    out, buf, st = [], "", 0
    for i, ch in enumerate(s):
        buf += ch
        if ch in "。；！？\n":
            out.append((buf, st, i + 1))
            buf, st = "", i + 1
    if buf:
        out.append((buf, st, len(s)))
    return out


def is_question(s: str) -> bool:
    t = s.strip()
    return t.startswith(("问：", "问:", "Q：", "Q:")) or t.endswith(("？", "?"))


def evidence_spans(seg: str):
    """可作证据的句子 [(raw, start, end)]：去「问：」行/疑问句/无标点目录行。"""
    out = []
    for raw, a, b in split_spans(seg):
        t = raw.strip()
        if not t or is_question(t) or len(flat(t)) < 8:
            continue
        if not any(ch in t for ch in "。，、；："):
            continue
        out.append((raw, a, b))
    return out


def evidence_sents(seg: str):
    return [raw for raw, _a, _b in evidence_spans(seg)]


def bigrams(s: str):
    n = flat(s)
    return {n[i:i + 2] for i in range(len(n) - 1)} if len(n) > 1 else {n}


def overlap(a: str, b: str):
    """a 的 bigram 有多少比例出现在 b 里（0..1）。"""
    ga = bigrams(a)
    if not ga:
        return 0.0
    return len(ga & bigrams(b)) / len(ga)


def f1(a: str, b: str):
    """bigram F1：既能抓「引文覆盖金标」，也能抓「金标覆盖引文」。"""
    ga, gb = bigrams(a), bigrams(b)
    if not ga or not gb:
        return 0.0
    inter = len(ga & gb)
    if not inter:
        return 0.0
    p = inter / len(ga)
    r = inter / len(gb)
    return 2 * p * r / (p + r)


def window_score(w: str, gold: str, query: str) -> float:
    sc = 0.8 * f1(w, gold) + 0.2 * overlap(query, w)
    if flat(w) and flat(w) in flat(query):
        sc -= 0.5  # 把问句当答案不算证据
    return sc


def best_window(seg: str, gold: str, query: str, maxlen: int = 130):
    """在段落里找与金标答案最贴合的连续窗口（整句拼接，保证是连续子串）。

    金标答案本来多是从这些页/条文摘的，所以用 bigram F1（双向）比单向重叠稳。
    """
    spans = evidence_spans(seg)
    if not spans:
        return "", 0.0
    if len(flat(seg)) <= maxlen:
        q = seg.strip()
        return q, round(window_score(q, gold, query), 3)
    best, best_s = "", -9.0
    n = len(spans)
    for i in range(n):
        for j in range(i, min(n, i + 2)):  # 最多两句，避免跨条堆砌
            a, b = spans[i][1], spans[j][2]
            w = seg[a:b]
            if len(flat(w)) > maxlen and j > i:
                break
            if len(flat(w)) < 12:
                continue
            sc = window_score(w, gold, query)
            if sc > best_s:
                best, best_s = w, sc
    if not best:
        return spans[0][0].strip(), 0.0
    return best.strip(), round(best_s, 3)


def locate(text: str, quote: str):
    """归一化逐字定位。返回 (offset_in_flat, context, quote_flat) 或 None。"""
    fq = flat(quote)
    ft = flat(text)
    if not fq or fq not in ft:
        return None
    off = ft.find(fq)
    ctx = ft[max(0, off - 20): off + len(fq) + 20]
    return {"offset": off, "context": ctx, "quote_flat": fq}


PAGE_MARK = ("E线问答", "政策问答", "一问一答", "问答库", "政策问答库")
FILE_TAIL = ("办法", "规定", "条例", "细则", "通知", "意见", "方案", "计划", "纲要",
             "法", "规范", "公告", "须知", "决定", "批复", "守则", "标准")


def cite_kind(cit: str, answer_title: str = "") -> str:
    """判断引用串是「页面级」还是「文件级」。页面级 = 只能引那张问答页本身。"""
    c = cit or ""
    if any(m in c for m in PAGE_MARK):
        return "page"
    nt, at = norm_title(c), norm_title(answer_title)
    if at and len(at) >= 6 and at in nt:
        return "page"
    return "file"


def strip_noise(cit: str) -> str:
    s = cit or ""
    for pat in TAIL_NOISE + BARE_NOISE:
        s = re.sub(pat, "", s)
    return s.strip()


def core_title(s: str) -> str:
    """去掉发文机关前缀（「关于」之前的部分）与文号尾巴，得到文件核心名。"""
    n = norm_title(strip_noise(s))
    i = n.find("关于")
    if i > 0:
        n = n[i:]
    return n


def squash(s: str) -> str:
    """去空白 + 去各种括号（文号比对用：国办发〔2019〕15 号 == 国办发201915号）。"""
    return re.sub(r"[〔〕\[\]［］【】\s\u00a0\u3000]", "", s or "")


def title_match(cit: str, docs: dict, answer_url: str = "", kind: str = "file"):
    """把引用串映射到语料文件。返回 [(doc_id, score, why)] 降序。

    kind='page' 时才允许用 answer_url 直接锁定问答页；kind='file' 必须靠标题/文号本身对上，
    避免把「住宅专项维修资金管理办法」错配到 qa-001。
    """
    base = norm_title(strip_noise(cit))
    core = core_title(cit)
    whs = [squash(w) for w in WENHAO.findall(cit or "")]
    res = []
    if kind == "page" and answer_url:
        for did, d in docs.items():
            if d["source_url"] == answer_url:
                res.append((did, 0.99, "answer_url"))
    for did, d in docs.items():
        dt = norm_title(d["title"])
        if not dt:
            continue
        dc = core_title(d["title"])
        pen = -0.05 if (kind == "file" and d["doc_type"] == "qa_page") else 0.0
        if base and base == dt:
            res.append((did, 0.98 + pen, "title_eq"))
        elif base and len(dt) >= 6 and dt in base:
            res.append((did, 0.90 + pen, "title_in_cit"))
        elif base and len(base) >= 6 and base in dt:
            res.append((did, 0.85 + pen, "cit_in_title"))
        elif core and dc and len(core) >= 8 and (core == dc or dc in core or core in dc):
            res.append((did, 0.88 + pen, "core_title"))
        else:
            r = SequenceMatcher(None, base, dt).ratio()
            if r >= 0.82:
                res.append((did, r * 0.85 + pen, "fuzzy"))
        if whs and any(w and (w in squash(dt) or w in squash(d["text"])) for w in whs):
            res.append((did, 0.93 + pen, "wenhao"))
    res.sort(key=lambda x: -x[1])
    return res
