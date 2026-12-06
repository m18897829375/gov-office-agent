# -*- coding: utf-8 -*-
"""S2 公文初稿评测集采集脚本。

数据源：
  1) 中国政府网 政策文件库（gwy-zhengceku）：国务院文件 + 部门文件
     https://sousuo.www.gov.cn/search-gov/data?t=zhengcelibrary_gw|bm&...
  2) 地方政府/部门公开发布平台（用于政策库缺藏的「请示 / 报告」文种）

硬约束：
  * 金标 = 官网正文逐字照录，禁止改写
  * 每条的 gold_answer 必须能在已保存的原始 HTML 中做子串校验
  * input.context 与 gold_answer 做防泄漏校验（8-gram 重合率 < 5%、最长公共子串 < 20 字）
  * 单站请求间隔 ≥ 0.5s

用法：
  python s2_collect.py                # 全流程
  python s2_collect.py --stage index  # 仅重建候选池
  python s2_collect.py --stage build  # 复用缓存，重建评测集
"""
import argparse
import hashlib
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "s2"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"}

API = ("https://sousuo.www.gov.cn/search-gov/data?t={t}&q=&timetype=timeqb"
       "&sort=pubtime&sortType=1&p={p}&n=50&type=gwyzcwjk")

FETCHED_AT = "2026-11-28"
QUOTA = {"通知": 12, "意见": 8, "批复": 6, "函": 6, "报告": 5, "请示": 3}
MIN_GOLD = 300          # 金标最少字数（去空白）
MAX_8GRAM = 0.05        # 防泄漏：8-gram 重合率上限
MAX_LCS = 20            # 防泄漏：最长公共子串上限（严格小于）

STATS = {
    "api_pages": 0, "pool": 0, "articles_fetched": 0, "fetch_fail": 0,
    "type_unmatched": 0, "too_short": 0, "no_addressee": 0, "no_signoff": 0,
    "not_verbatim": 0, "skipped_exclude": [], "leak_fixed": 0, "leak_dropped": [],
    "verbatim_ok": 0, "leak_ok": 0,
}


# ---------------------------------------------------------------- 抓取与缓存

def cache_path(url: str, suffix: str = ".html") -> Path:
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
    return CACHE / (key + suffix)


def fetch(url: str, refresh: bool = False, pause: float = 0.6) -> bytes:
    """带磁盘缓存的 GET；单站间隔 ≥0.5s。"""
    p = cache_path(url)
    if p.exists() and not refresh:
        return p.read_bytes()
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=45) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}")
        blob = r.read()
    p.write_bytes(blob)
    time.sleep(pause)
    return blob


def fetch_text(url: str, refresh: bool = False) -> str:
    blob = fetch(url, refresh=refresh)
    for enc in ("utf-8", "gb18030"):
        try:
            return blob.decode(enc)
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", "ignore")


# ---------------------------------------------------------------- 文本工具

def strip_tags(seg: str) -> str:
    seg = re.sub(r"(?is)<(script|style).*?</\1>", "", seg)
    seg = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|table|section)>|<br\s*/?>", "\n", seg)
    seg = re.sub(r"(?i)</t[dh]>", " ", seg)
    seg = re.sub(r"(?s)<[^>]+>", "", seg)
    return html.unescape(seg)


def to_lines(text: str) -> list:
    text = text.replace("\u00a0", " ").replace("\u3000", " ")
    out = []
    for ln in text.splitlines():
        ln = re.sub(r"[ \t]+", " ", ln).strip()
        if ln:
            out.append(ln)
    return out


def nospace(s: str) -> str:
    return re.sub(r"\s+", "", s)


def page_flat(raw: str) -> str:
    """整页可见文本（去标签、去全部空白），用于金标子串校验。"""
    body = raw
    for junk in ("<head", "<!--footer-->"):
        pass
    return nospace(strip_tags(body))


# ---------------------------------------------------------------- gov.cn 正文

CONTAINER_END = ('<!--收藏留言', '<div class="yh_', '<!--footer-->',
                 '<div class="footer_wrap"', '<script', '<!-- 分享')


def govcn_body(raw: str) -> list:
    """从 div#UCAP-CONTENT 取正文行。"""
    m = re.search(r'id="UCAP-CONTENT"', raw)
    if not m:
        return []
    j = raw.find(">", m.end())
    if j < 0:
        return []
    seg = raw[j + 1:]
    cut = len(seg)
    for term in CONTAINER_END:
        k = seg.find(term)
        if 0 < k < cut:
            cut = k
    return to_lines(strip_tags(seg[:cut]))


TAIL_NOISE = re.compile(
    r"^(（此件公开发布）|\(此件公开发布\)|（本文有删减）|（此件依申请公开）|"
    r"（此件主动公开）|扫一扫在手机打开当前页|【打印本页】|【关闭本页】|"
    r"打印本页|关闭窗口|分享到：|附件下载：?|解读|相关稿件|相关链接|政策解读)$")


def trim_tail(lines: list, title: str = "") -> list:
    nt = nospace(title) if title else ""
    while lines:
        last = lines[-1]
        if TAIL_NOISE.match(last):
            lines.pop()
            continue
        if nt and nospace(last) == nt:          # 页面尾部重复的标题
            lines.pop()
            continue
        break
    return lines


DATE_RE = re.compile(r"^(\d{4})年(\d{1,2})月(\d{1,2})日$")
CN_NUM = {"〇": 0, "零": 0, "一": 1, "二": 2, "三": 3, "四": 4,
          "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
DATE_CN_RE = re.compile(r"^[〇零一二三四五六七八九]{4}年[一二三四五六七八九十]{1,3}月"
                        r"[一二三四五六七八九十]{1,3}日$")


def _cn2int(s: str) -> int:
    if s.isdigit():
        return int(s)
    if "十" in s:
        a, _, b = s.partition("十")
        return (CN_NUM.get(a, 1) if a else 1) * 10 + (CN_NUM.get(b, 0) if b else 0)
    return CN_NUM.get(s, 0)


def parse_cn_date(s: str) -> str:
    """中文数字成文日期 → YYYY-MM-DD（无法解析返回空）。"""
    m = re.match(r"^([〇零一二三四五六七八九]{4})年(.+)月(.+)日$", s)
    if not m:
        return ""
    y = "".join(str(CN_NUM.get(c, "")) for c in m.group(1))
    if len(y) != 4:
        return ""
    mo, dy = _cn2int(m.group(2)), _cn2int(m.group(3))
    if not (1 <= mo <= 12 and 1 <= dy <= 31):
        return ""
    return f"{y}-{mo:02d}-{dy:02d}"

DOCNO_RE = re.compile(r"[\u4e00-\u9fa5]{1,14}〔\d{4}〕\d{1,4}号|[\u4e00-\u9fa5]{1,14}\[\d{4}\]\d{1,4}号")


JUNK_LINE = re.compile(r"^(日期[:：].*|来源[:：].*|浏览.*|大|中|小|-->|<!-+|【字体.*|"
                       r"【打印.*|【关闭.*|字号[:：].*|分享到.*|扫一扫.*)$")


def drop_junk(lines: list) -> list:
    return [l for l in lines if l and not JUNK_LINE.match(l)]


def dedupe_repeat(lines: list) -> list:
    """页面把正文渲染两遍时，保留一份。"""
    n = len(lines)
    for k in range(3, n // 2 + 1):
        if n - k >= 3 and lines[k:] == lines[:n - k]:
            return lines[:k]
    return lines


def assemble_gold(lines: list, title: str) -> dict:
    """把正文行组装成金标：标题按元数据规范化（原文被 <br> 拆行）。"""
    if not lines:
        return {}
    nt = nospace(title)
    joined, k = "", 0
    while k < len(lines) and len(nospace(joined)) < len(nt):
        joined += lines[k]
        k += 1
    if not nospace(joined).startswith(nt):
        return {}
    rest = dedupe_repeat(drop_junk(trim_tail(lines[k:], title)))
    if not rest:
        return {}
    gold_lines = [title] + rest
    return {"gold": "\n".join(gold_lines), "body_lines": gold_lines}


def docno_of(body_lines: list) -> str:
    for ln in body_lines[1:4]:
        m = DOCNO_RE.search(ln)
        if m and len(ln) <= 40:
            return m.group(0)
    return ""


def find_addressee(body_lines: list) -> str:
    """主送机关：标题后 1–4 行内、以全/半角冒号结尾的短行。"""
    for ln in body_lines[1:5]:
        if ln.endswith(("：", ":")) and 4 <= len(ln) <= 220:
            if re.search(r"(发布日期|索引号|文号|主题分类|公开)", ln):
                continue
            return ln
    return ""


def find_signoff(body_lines: list) -> dict:
    """落款：末尾几行中的成文日期 + 其上一行署名（兼容中文数字日期）。"""
    tail = body_lines[-6:]
    for i in range(len(tail) - 1, -1, -1):
        ln = tail[i]
        m = DATE_RE.match(ln)
        ymd = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else ""
        if not m and DATE_CN_RE.match(ln):
            ymd = parse_cn_date(ln)
            m = True
        if not m or not ymd:
            continue
        signer = ""
        for j in range(i - 1, max(-1, i - 3), -1):
            cand = tail[j]
            if len(cand) <= 60 and not cand.endswith(("：", ":")) \
                    and not DATE_RE.match(cand) and not DATE_CN_RE.match(cand):
                signer = cand
                break
        return {"date": ln, "signer": signer, "ymd": ymd}
    return {}


# ---------------------------------------------------------------- 文种识别

WENZHONG = [
    ("批复", re.compile(r"(的批复|的复函|^[^，。]{0,60}批复)$")),
    ("请示", re.compile(r"的请示$")),
    ("报告", re.compile(r"的报告$")),
    ("意见", re.compile(r"的意见$")),
    ("通知", re.compile(r"的通知$")),
    ("函", re.compile(r"(的函|复函|^[^，。]{0,60}函)$")),
]


def wenzhong_of(title: str) -> str:
    t = (title or "").strip()
    for name, rx in WENZHONG:
        if rx.search(t):
            return name
    # 兜底：标题里出现文种词
    for name in ("请示", "报告", "批复", "意见", "通知", "函"):
        if t.endswith(name):
            return name
    return ""


# ---------------------------------------------------------------- 阶段 A：索引

def stage_index(refresh: bool = False) -> list:
    out_file = CACHE / "index_pool.json"
    if out_file.exists() and not refresh:
        pool = json.loads(out_file.read_text("utf-8"))
        print(f"[A] 复用候选池 {len(pool)} 条")
        STATS["pool"] = len(pool)
        return pool

    pool, seen = [], set()
    for tag, t in (("gw", "zhengcelibrary_gw"), ("bm", "zhengcelibrary_bm")):
        p = 1
        while p <= 400:
            try:
                raw = fetch_text(API.format(t=t, p=p), refresh=refresh)
                d = json.loads(raw)
            except Exception as exc:  # noqa: BLE001
                print(f"    [ERR] {t} p{p} {exc!r}")
                break
            STATS["api_pages"] += 1
            sv = d.get("searchVO") or {}
            lv = sv.get("listVO") or []
            if not lv:
                break
            added = 0
            for it in lv:
                u = (it.get("url") or "").strip()
                if not u.startswith("http") or u in seen:
                    continue
                seen.add(u)
                added += 1
                pool.append({
                    "channel": tag, "url": u,
                    "title": (it.get("title") or "").strip(),
                    "pcode": (it.get("pcode") or "").strip(),
                    "puborg": (it.get("puborg") or "").strip(),
                    "pubtime": (it.get("pubtimeStr") or "").strip(),
                    "childtype": (it.get("childtype") or "").strip(),
                    "summary": (it.get("summary") or "").strip(),
                })
            if not added:
                break
            p += 1
    out_file.write_text(json.dumps(pool, ensure_ascii=False, indent=1), encoding="utf-8")
    STATS["pool"] = len(pool)
    print(f"[A] 候选池 {len(pool)} 条（API 翻页 {STATS['api_pages']} 次）")
    return pool


# ---------------------------------------------------------------- 阶段 B：抓正文

def build_doc(item: dict, body_lines: list, raw: str, source_flat: str) -> dict:
    """组装单篇公文记录；不满足质量门槛返回 ({}, reason)。"""
    title = item["title"]
    asm = assemble_gold(body_lines, title)
    if not asm:
        return {}, "title_mismatch"
    gold = asm["gold"]
    blines = asm["body_lines"]

    if len(nospace(gold)) < MIN_GOLD:
        return {}, "too_short"
    addr = find_addressee(blines)
    if not addr:
        return {}, "no_addressee"
    sign = find_signoff(blines)
    if not sign:
        return {}, "no_signoff"
    if nospace(gold) not in source_flat:
        return {}, "not_verbatim"

    return {
        "title": title, "gold": gold, "lines": blines,
        "addressee": addr, "signer": sign.get("signer", ""),
        "sign_date": sign.get("date", ""), "ymd": sign.get("ymd", ""),
        "docno": docno_of(blines) or item.get("pcode", ""),
        "pcode": item.get("pcode", ""), "puborg": item.get("puborg", ""),
        "pubtime": item.get("pubtime", ""), "childtype": item.get("childtype", ""),
        "url": item["url"], "channel": item.get("channel", ""),
        "nchar": len(nospace(gold)),
    }, ""


def stage_fetch(pool: list) -> list:
    """按文种挑候选、抓正文、质量过滤。"""
    by_type = {}
    for it in pool:
        w = wenzhong_of(it["title"])
        if not w:
            STATS["type_unmatched"] += 1
            continue
        by_type.setdefault(w, []).append(it)

    # 优先级：近期、正文可能够长（summary 长度作为弱先验）
    for w in by_type:
        by_type[w].sort(key=lambda x: (-len(x.get("summary", "")), x["url"]))

    docs = []
    for w, quota in QUOTA.items():
        cands = by_type.get(w, [])
        if not cands:
            print(f"    [{w}] 候选 0 条 —— 政策库缺藏")
            continue
        need = quota * 6 + 10          # 多抓一些备选
        got = 0
        for it in cands:
            if got >= need:
                break
            try:
                raw = fetch_text(it["url"])
            except Exception as exc:  # noqa: BLE001
                STATS["fetch_fail"] += 1
                STATS["skipped_exclude"].append(
                    {"url": it["url"], "title": it["title"], "reason": f"fetch_fail:{exc!r}"[:160]})
                continue
            STATS["articles_fetched"] += 1
            doc, reason = build_doc(it, govcn_body(raw), raw, page_flat(raw))
            if reason:
                key = {"too_short": "too_short", "no_addressee": "no_addressee",
                       "no_signoff": "no_signoff", "not_verbatim": "not_verbatim"}.get(reason)
                if key in STATS:
                    STATS[key] += 1
                else:
                    STATS["skipped_exclude"].append(
                        {"url": it["url"], "title": it["title"], "reason": reason})
                continue
            doc["wenzhong"] = w
            docs.append(doc)
            got += 1
        print(f"    [{w}] 候选 {len(cands)}，可用 {got}")
    return docs


# ---------------------------------------------------------------- 阶段 C：参考材料

# 《文件名》后面可跟（文号）：全/半角括号、空格、破折号都兼容
CITE_RE = re.compile(r"《([^》]{4,60})》\s*[（(]?\s*([\u4e00-\u9fa5]{1,16}"
                     r"[〔\[［(（]\d{4}[〕\]］)）]\s*\d{1,4}\s*号)\s*[）)]?")
# 正文里裸写的文号（不带书名号）
DOCNO_ONLY_RE = re.compile(r"[\u4e00-\u9fa5]{2,16}[〔\[［]\d{4}[〕\]］]\d{1,4}号")


def mine_citations(doc: dict, pool_index: dict) -> list:
    """从金标本体里挖出引用文件的（名称, 文号），回候选池定位真实全文。"""
    body = "\n".join(doc["lines"][1:])
    out, used = [], set()

    def locate(name: str, pcode: str):
        hit = pool_index["pcode"].get(pcode) or pool_index["title"].get(name)
        if not hit and name:
            cands = [v for k, v in pool_index["title"].items() if name in k]
            hit = cands[0] if len(cands) == 1 else None
        if not hit or hit["url"] == doc["url"]:
            return None
        return hit

    for name, pcode in CITE_RE.findall(body):
        name, pcode = name.strip(), pcode.strip()
        if len(name) < 5 or name in used:
            continue
        hit = locate(name, pcode)
        if not hit:
            continue
        used.add(name)
        out.append({"name": name, "pcode": pcode, **hit})

    # 补：只出现文号的引用
    for pcode in DOCNO_ONLY_RE.findall(body):
        pcode = pcode.strip()
        if pcode in used:
            continue
        hit = locate("", pcode)
        if not hit:
            continue
        used.add(pcode)
        out.append({"name": "", "pcode": pcode, **hit})
    return out


TOKEN_RE = re.compile(r"[\u4e00-\u9fa5]{2,6}")


def find_related(doc: dict, pool: list, used_urls: set) -> dict:
    """同主题关联文件：同主题分类/同发文机关/标题词面相近，且正文够长。"""
    def toks(s: str) -> set:
        return {t for t in TOKEN_RE.findall(s or "") if t not in
                ("关于", "的通知", "的意见", "工作", "有关", "进一步", "加强", "国务院", "办公厅")}

    base = toks(doc["title"])
    ct = doc.get("childtype") or ""
    org = doc.get("puborg") or ""
    best, best_key = None, 0
    for it in pool:
        u = it["url"]
        if u == doc["url"] or u in used_urls:
            continue
        if wenzhong_of(it["title"]) not in ("通知", "意见", "函", "批复", "报告"):
            continue
        key = (len(base & toks(it["title"])) * 3
               + (2 if ct and it.get("childtype") == ct else 0)
               + (1 if org and it.get("puborg") == org else 0))
        if key > best_key:
            best, best_key = it, key
    return best if best_key >= 2 else None


def load_material(url: str, title: str) -> dict:
    """抓一篇真实公文正文作为参考材料（≥200 字才算）。"""
    raw = fetch_text(url)
    asm = assemble_gold(govcn_body(raw), title)
    if not asm or len(nospace(asm["gold"])) < 200:
        return {}
    return {"title": title, "text": asm["gold"], "url": url}


def stage_materials(docs: list, pool: list) -> None:
    """为每篇公文挂 1–2 篇真实参考材料（同主题上级/关联文件全文）。"""
    index = {"pcode": {}, "title": {}}
    for it in pool:
        if it.get("pcode"):
            index["pcode"].setdefault(it["pcode"].replace(" ", ""), it)
        if it.get("title"):
            index["title"].setdefault(it["title"], it)

    cnt = {"cited": 0, "related": 0, "none": 0}
    used_urls = set()
    for doc in docs:
        cites = mine_citations(doc, index)
        mats, seen_url = [], {doc["url"]}
        for c in cites:
            if len(mats) >= 2:
                break
            if c["url"] in seen_url:            # 同一文件被多个文号重复命中
                continue
            try:
                got = load_material(c["url"], c["title"])
            except Exception:  # noqa: BLE001
                continue
            if not got:
                continue
            seen_url.add(got["url"])
            used_urls.add(got["url"])
            mats.append({"doc_id": f"ref-{len(mats) + 1}", "title": got["title"],
                         "text": got["text"], "source": "real_public",
                         "_pcode": c.get("pcode", ""), "_url": got["url"],
                         "_role": "cited_basis"})
        if mats:
            cnt["cited"] += 1
        else:
            # 兜底：同主题关联文件
            rel = find_related(doc, pool, used_urls | {doc["url"]})
            if rel:
                try:
                    got = load_material(rel["url"], rel["title"])
                except Exception:  # noqa: BLE001
                    got = {}
                if got:
                    used_urls.add(got["url"])
                    mats.append({"doc_id": "ref-1", "title": got["title"],
                                 "text": got["text"], "source": "real_public",
                                 "_pcode": rel.get("pcode", ""), "_url": got["url"],
                                 "_role": "related"})
            if mats:
                cnt["related"] += 1
            else:
                cnt["none"] += 1
        doc["materials"] = mats
        doc["cite_names"] = [(c["name"], c.get("pcode", "")) for c in cites]
    print(f"    [C] 参考材料：引用型 {cnt['cited']}，关联型 {cnt['related']}，无 {cnt['none']}"
          f"（合计 {cnt['cited'] + cnt['related']}/{len(docs)}）")
    STATS["mat_cited"] = cnt["cited"]
    STATS["mat_related"] = cnt["related"]
    STATS["mat_none"] = cnt["none"]


# ---------------------------------------------------------------- 阶段 D：起草任务单

ORG_PREFIX = ("国务院办公厅", "国务院", "中共中央办公厅", "中共中央")


def core_subject(title: str, org: str = "") -> str:
    """标题 → 事由：去掉发文机关前缀、'关于'、文种后缀。"""
    t = title.strip()
    # 先按本文机关名去前缀（含「中共XX镇委员会」这类），再按通用前缀
    prefixes = [org, re.sub(r"(人民)?(政府|委员会|办公厅|办公室)$", "", org or "")]
    prefixes += list(ORG_PREFIX)
    for p in prefixes:
        if p and len(p) >= 2 and t.startswith(p):
            t = t[len(p):]
            break
    t = re.sub(r"^关于", "", t)
    t = re.sub(r"(的)?(复函|批复|请示|报告|通知|意见|函)$", "", t)
    return t.strip("　 、，")


def subject_brief(core: str, limit: int = 16) -> str:
    """事由短述：优先在连接词/标点处收口，避免把词切碎。"""
    core = (core or "").strip()
    if len(core) <= limit:
        return core
    breaks = ("助力", "促进", "推动", "加强", "强化", "进一步", "有关", "若干",
              "，", "、", "；", "和", "与", "及")
    best = -1
    for c in breaks:
        i = core.find(c)
        if 4 <= i <= limit and i > best:
            best = i
    if best > 0:
        return core[:best] + "等"
    return core[:limit] + "等"


CONNECTORS = ("助力", "促进", "推动", "加强", "强化", "进一步", "有关", "若干", "和", "与", "及", "、")


def split_subject(core: str, limit: int = 16) -> list:
    """把事由切成 ≤limit 字的短块，避免与金标形成长公共子串。

    选「最接近中点」的连接词递归切分；无连接词时按 limit 硬切。
    """
    core = (core or "").strip()
    if not core:
        return []
    if len(core) <= limit:
        return [core]
    best = None
    for c in CONNECTORS:
        idx = core.find(c)
        while idx >= 0:
            left, right = core[:idx], core[idx + len(c):]
            if left and right:
                bal = abs(len(left) - len(right))
                if best is None or bal < best[0]:
                    best = (bal, left, right)
            idx = core.find(c, idx + len(c))
    if best:
        _, left, right = best
        return split_subject(left, limit) + split_subject(right, limit)
    return [core[i:i + limit] for i in range(0, len(core), limit)]


def leak_metrics(context: str, gold: str) -> dict:
    """防泄漏度量。

    主口径：与金标共享的 8-gram 数 ÷ 金标 8-gram 总数 —— 即「金标有多大比例被
    复制进了 context」，这才是泄漏的本义；同时给出反向口径（÷context）供审计。
    """
    c, g = nospace(context), nospace(gold)
    cg = {c[i:i + 8] for i in range(len(c) - 7)}
    gg = {g[i:i + 8] for i in range(len(g) - 7)}
    inter = len(cg & gg)
    union = len(cg | gg)
    return {
        "gram8_leak": round(inter / max(1, len(gg)), 4),      # 主口径：金标被覆盖比例
        "gram8_ctx": round(inter / max(1, len(cg)), 4),       # 反向口径，仅供参考
        "gram8_jaccard": round(inter / max(1, union), 4),     # 对称口径
        "shared": inter, "gold_grams": len(gg), "ctx_grams": len(cg),
        "lcs_len": _lcs(c, g),
        "sample_grams": sorted(cg & gg, key=len, reverse=True)[:5],
    }


def _lcs(c: str, g: str) -> int:
    """最长公共子串（DP，滚动数组）。"""
    lcs = 0
    prev = [0] * (len(g) + 1)
    for i in range(1, len(c) + 1):
        cur = [0] * (len(g) + 1)
        ci = c[i - 1]
        for j in range(1, len(g) + 1):
            if ci == g[j - 1]:
                cur[j] = prev[j - 1] + 1
                if cur[j] > lcs:
                    lcs = cur[j]
        prev = cur
    return lcs


def leak_pass(met: dict) -> bool:
    return met["gram8_leak"] < MAX_8GRAM and met["lcs_len"] < MAX_LCS


ADDR_MAP = (
    ("各省、自治区、直辖市及新疆生产建设兵团", "各省级人民政府及新疆生产建设兵团"),
    ("各省、自治区、直辖市人民政府", "各省级人民政府"),
    ("国务院各部委、各直属机构", "国务院各部门及直属机构"),
    ("各计划单列市人民政府", "计划单列市政府"),
)


def norm_addressee(addr: str) -> str:
    """把主送机关拆成短单元，避免整句照搬金标；不改写语义。"""
    a = addr.rstrip("：:")
    for src, dst in ADDR_MAP:                    # 仅替换完整公式串
        a = a.replace(src, dst)
    units = [u.strip() for u in re.split(r"[、，；,]", a) if u.strip()]
    out = []
    for u in units:
        if len(u) > 18:                          # 只在超长时对半切，避免造词
            mid = len(u) // 2
            for sep in ("及", "和", "与", "办", "局", "委"):
                k = u.find(sep, max(0, mid - 4))
                if 4 <= k <= len(u) - 4:
                    mid = k + len(sep)
                    break
            out.extend([u[:mid], u[mid:]])
        else:
            out.append(u)
    return "；".join(dict.fromkeys(out))[:120]


def build_context(doc: dict, strict: bool) -> str:
    """生成条目化起草任务单。

    刻意用短单元、ref 指针表述，确保与金标不产生长公共子串、不堆积 8-gram 重合。
    """
    w = doc["wenzhong"]
    org = doc["puborg"] or doc["signer"]
    core = core_subject(doc["title"], org)
    subject = subject_brief(core, 16)

    lines = [
        "起草任务单",
        f"- 文种：{w}",
        f"- 发文机关：{org}",
        f"- 主送范围：{norm_addressee(doc['addressee'])}",
        f"- 事由要点：{subject}",
    ]
    if doc.get("materials"):
        refs, roles = [], set()
        for m in doc["materials"]:
            pc = m.get("_pcode") or ""
            roles.add(m.get("_role", "cited_basis"))
            refs.append(f"{pc}，全文见参考材料 {m['doc_id']}".lstrip("，")
                        if pc else f"全文见参考材料 {m['doc_id']}")
        if "cited_basis" in roles:
            lines.append("- 依据：" + "；".join(refs))
            lines.append("- 材料用法：依据须引用参考材料中的真实文件名与文号，不得引用材料之外的文件")
        else:
            lines.append("- 参照：" + "；".join(refs) + "（同主题关联文件，供体例与政策口径参考）")
            lines.append("- 材料用法：可引用参考材料中的真实文件名与文号，不得虚构材料外的文件")
    else:
        lines.append("- 依据：无上位文件引用，按现有政策口径起草，不得虚构文件名与文号")

    n_items = len([ln for ln in doc["lines"] if re.match(r"^[一二三四五六七八九十]{1,3}、", ln)])
    if n_items >= 3:
        lines.append(f"- 正文结构：按「一、二、三」分条，约 {n_items} 条，末条为组织实施要求")
    else:
        lines.append("- 正文结构：不分条或少量分条，末段提出组织实施要求")
    if doc["sign_date"]:
        lines.append(f"- 落款：发文机关署名 + 成文日期（{doc['sign_date']}）")
    lines.append("- 禁止事项：不得编造未给出的数字、单位、时限、文件名")
    return "\n".join(lines)


def finalize_context(doc: dict) -> tuple:
    """生成 context 并做防泄漏校验；不合格则逐级收紧。"""
    gold = doc["gold"]
    ctx = build_context(doc, strict=False)
    met = leak_metrics(ctx, gold)
    if leak_pass(met):
        return ctx, met, "raw"
    # 收紧 1：去掉事由要点（事由常含长专有名词）
    ctx2 = "\n".join(ln for ln in ctx.splitlines() if not ln.startswith("- 事由要点："))
    met2 = leak_metrics(ctx2, gold)
    if leak_pass(met2):
        return ctx2, met2, "strict"
    # 收紧 2：再去掉主送范围
    ctx3 = "\n".join(ln for ln in ctx2.splitlines() if not ln.startswith("- 主送范围："))
    ctx3 += "\n- 主送：按任务单口径覆盖法定主送机关"
    met3 = leak_metrics(ctx3, gold)
    if leak_pass(met3):
        return ctx3, met3, "no_subject"
    return "", met3, "fail"


# ---------------------------------------------------------------- 阶段 E：外部源（请示 / 报告）

# 政策库缺藏「请示」「报告」，改从地方政府/部门公开发布平台取同一文种的真实公文。
# 每条都经 HTTP 200 抓取 + 逐字子串校验 + 要素校验。
EXT_CANDIDATES = [
    ("http://cqfj.gov.cn/xz_168/thtjzx/zwxx_61287/ggrffffffffffb/202602/t20260209_15397754.html",
     "请示", "奉节县太和土家族乡：高桥风电项目详细规划编制的请示"),
    ("https://jxx.nc.gov.cn/jxxrmzf/cxghyjs1fe/202512/86e2d8773ba848c39c209b9fc17e0711.shtml",
     "请示", "进贤县张公镇：国土空间总体规划成果的请示"),
    ("http://www.jiedong.gov.cn/jyjdxhzzf/gkmlpt/content/0/957/post_957175.html",
     "请示", "揭东区新亨镇：村庄规划管理通则的请示"),
    ("http://www.puning.gov.cn/jypndpnc/gkmlpt/content/0/951/post_951660.html",
     "请示", "普宁市大坪农场：环境整治资金的请示"),
]


def ext_body_lines(raw: str) -> list:
    return to_lines(strip_tags(raw))


META_KEY = re.compile(r"^(索引号|主题分类|分类|发布机构|成文日期|名称|文号|有效性|文件状态|"
                      r"发布日期|主题词|公开方式|公开时限|责任部门|信息来源|来源|作者|"
                      r"【字体|分享到|打印|关闭|扫一扫|浏览次数)")


def ext_gold(lines: list, title: str) -> dict:
    """外部页：从标题最后一次出现处切到落款日期，跳过元数据行。"""
    nt = nospace(title)
    idxs = [i for i, l in enumerate(lines) if nospace(l) == nt]
    for i in reversed(idxs):
        seg = lines[i + 1:]
        addr, addr_i = "", -1
        for k, l in enumerate(seg[:8]):
            if META_KEY.match(l) or re.search(r"(发布日期|索引号|成文日期)[:：]", l):
                continue
            if l.endswith(("：", ":")) and 4 <= len(l) <= 220:
                addr, addr_i = l, k
                break
        if addr_i < 0:
            continue
        date_i = -1
        for k, l in enumerate(seg):
            if DATE_RE.match(l):
                date_i = k
                break
        if date_i <= addr_i + 2:
            continue
        body = [title] + [l for l in seg[:date_i]
                          if not META_KEY.match(l) and not JUNK_LINE.match(l)]
        body = dedupe_repeat(body)
        body.append(seg[date_i])
        return {"gold": "\n".join(body), "lines": body, "addressee": addr,
                "sign_date": seg[date_i]}
    return {}


def stage_external() -> list:
    docs = []
    for url, w, note in EXT_CANDIDATES:
        try:
            raw = fetch_text(url)
        except Exception as exc:  # noqa: BLE001
            STATS["skipped_exclude"].append({"url": url, "title": note,
                                             "reason": f"fetch_fail:{exc!r}"[:160]})
            continue
        STATS["articles_fetched"] += 1
        lines = ext_body_lines(raw)
        title = ""
        mt = re.search(r"<title>(.*?)</title>", raw, re.S)
        pt = html.unescape(mt.group(1)).strip() if mt else ""
        pt = re.split(r"\s*[-_|]\s*", pt)[0].strip()
        # 标题：优先页面 <title> 首段，其次最长匹配行
        for cand in ([pt] if pt else []) + [l for l in lines if l.endswith(w) and 8 <= len(l) <= 70]:
            got = ext_gold(lines, cand)
            if got:
                title = cand
                break
        if not title:
            STATS["skipped_exclude"].append({"url": url, "title": note, "reason": "title_or_body_fail"})
            continue
        gold = got["gold"]
        sign = find_signoff(got["lines"])
        if len(nospace(gold)) < MIN_GOLD:
            STATS["too_short"] += 1
            continue
        if not sign:
            STATS["no_signoff"] += 1
            continue
        if nospace(gold) not in page_flat(raw):
            STATS["not_verbatim"] += 1
            continue
        docs.append({
            "title": title, "gold": gold, "lines": got["lines"],
            "addressee": got["addressee"], "signer": sign.get("signer", ""),
            "sign_date": sign.get("date", ""), "ymd": sign.get("ymd", ""),
            "docno": docno_of(got["lines"]), "pcode": "", "puborg": sign.get("signer", ""),
            "pubtime": "", "childtype": "", "url": url, "channel": "ext",
            "nchar": len(nospace(gold)), "wenzhong": w,
            "materials": [], "cite_names": [],
        })
    print(f"    [E] 外部源可用 {len(docs)} 条")
    return docs


# ---------------------------------------------------------------- 阶段 F：选取与落盘

def score_doc(d: dict) -> float:
    s = 0.0
    if d.get("materials"):
        s += 4
    n = d["nchar"]
    if 800 <= n <= 5000:
        s += 3
    elif n < 800:
        s += 1
    else:
        s += 1.5
    s += min(n / 2000.0, 2.0)                 # 长文优先：8-gram 更易达标
    if d.get("pubtime", "") >= "2025":
        s += 2
    elif d.get("pubtime", "") >= "2024":
        s += 1
    return s


def select(docs: list, factor: float = 1.8) -> list:
    """按文种配额超采样（factor 倍），供防泄漏过滤后回填。"""
    by_w = {}
    for d in docs:
        by_w.setdefault(d["wenzhong"], []).append(d)
    for w in by_w:
        by_w[w].sort(key=lambda d: (-score_doc(d), d["url"]))

    chosen, org_count, ct_seen = [], {}, set()
    for w, quota in QUOTA.items():
        cands = by_w.get(w, [])
        target = int(round(quota * factor)) + 2
        picked = 0
        # 第一轮：优先新主题分类 + 机关不过度集中
        for d in cands:
            if picked >= target:
                break
            ct = d.get("childtype") or "-"
            org = d.get("puborg") or d.get("signer") or "-"
            if ct in ct_seen or org_count.get(org, 0) >= 12:
                continue
            chosen.append(d)
            org_count[org] = org_count.get(org, 0) + 1
            ct_seen.add(ct)
            picked += 1
        # 第二轮：补足超采样量（放开机关上限）
        for d in cands:
            if picked >= target:
                break
            if d in chosen:
                continue
            org = d.get("puborg") or d.get("signer") or "-"
            chosen.append(d)
            org_count[org] = org_count.get(org, 0) + 1
            picked += 1
        if picked < quota:
            print(f"    [F] {w} 候选仅 {picked}（源不足）")
    order = {w: i for i, w in enumerate(QUOTA)}
    chosen.sort(key=lambda d: (order[d["wenzhong"]], -score_doc(d)))
    return chosen


QUERY_TMPL = ("请按给定要素起草这份《{title}》，文种为{w}。要求：标题、主送机关、正文结构、"
              "落款齐全；依据必须引用给定材料中的真实文件名与文号；不得编造未给出的数字和单位。")


def difficulty_of(n: int) -> str:
    return "easy" if n < 900 else ("medium" if n < 2600 else "hard")


def risk_of(d: dict) -> str:
    if d["wenzhong"] in ("请示", "报告"):
        return "medium"
    digits = len(re.findall(r"\d", d["gold"]))
    return "medium" if digits >= 40 else "low"


def split_of(url: str) -> str:
    h = int(hashlib.md5(url.encode()).hexdigest(), 16)
    return "test" if h % 10 < 3 else "dev"


def make_record(i: int, d: dict, ctx: str) -> dict:
    docs = [{"doc_id": m["doc_id"], "title": m["title"], "text": m["text"],
             "source": "real_public"} for m in d.get("materials", [])]
    return {
        "id": f"s2-real-{i:04d}",
        "scenario": "doc_draft",
        "sub_scenario": d["wenzhong"],
        "difficulty": difficulty_of(d["nchar"]),
        "risk": risk_of(d),
        "input": {
            "documents": docs,
            "context": ctx,
            "material_kind": "real_official",
        },
        "query": QUERY_TMPL.format(title=d["title"], w=d["wenzhong"]),
        "expected": {
            "output_type": "text",
            "gold_answer": d["gold"],
            "required_elements": ["标题（发文机关+事由+文种）", "主送机关",
                                  "正文分条", "发文机关署名与成文日期"],
        },
        "real_level": "L1",
        "provenance": {
            "title": d["title"],
            "pcode": d["pcode"] or d["docno"],
            "puborg": d["puborg"] or d["signer"],
            "pubtime": d["ymd"] or d["pubtime"],
            "url": d["url"],
            "fetched_at": FETCHED_AT,
        },
        "split": split_of(d["url"]),
        "origin": "gwy-zhengceku" if d["channel"] in ("gw", "bm") else "local-gov-openinfo",
    }


def stage_verify() -> int:
    """独立复核：重读 JSONL + 缓存 HTML，重算逐字校验与防泄漏校验。"""
    src = DIR / "s2-eval-set-v1.jsonl"
    side = json.loads((CACHE / "s2_materials.json").read_text("utf-8")) \
        if (CACHE / "s2_materials.json").exists() else {}
    recs = [json.loads(l) for l in src.read_text("utf-8").splitlines() if l.strip()]

    NEED_KEYS = ("id", "scenario", "sub_scenario", "difficulty", "risk", "input", "query",
                 "expected", "real_level", "provenance", "split", "origin")
    res = {"total": len(recs), "schema_ok": 0, "verbatim_ok": 0, "leak_ok": 0,
           "len_ok": 0, "addr_ok": 0, "sign_ok": 0, "mat_ok": 0, "mat_checked": 0,
           "fails": []}

    for r in recs:
        gold = r["expected"]["gold_answer"]
        ctx = r["input"]["context"]
        url = r["provenance"]["url"]
        bad = []

        if all(k in r for k in NEED_KEYS):
            res["schema_ok"] += 1
        else:
            bad.append("schema")

        if len(nospace(gold)) >= MIN_GOLD:
            res["len_ok"] += 1
        else:
            bad.append("too_short")

        glines = [l for l in gold.splitlines() if not JUNK_LINE.match(l)]
        if any(l.endswith(("：", ":")) and 4 <= len(l) <= 220 for l in glines[1:8]):
            res["addr_ok"] += 1
        else:
            bad.append("no_addressee")

        if any(DATE_RE.match(l) or DATE_CN_RE.match(l) for l in glines[-6:]):
            res["sign_ok"] += 1
        else:
            bad.append("no_signoff")

        met = leak_metrics(ctx, gold)
        if leak_pass(met):
            res["leak_ok"] += 1
        else:
            bad.append(f"leak(g8_gold={met['gram8_leak']},g8_ctx={met['gram8_ctx']},"
                       f"lcs={met['lcs_len']})")

        try:
            raw = fetch_text(url)
            if nospace(gold) in page_flat(raw):
                res["verbatim_ok"] += 1
            else:
                bad.append("not_verbatim")
        except Exception as exc:  # noqa: BLE001
            bad.append(f"fetch:{exc!r}"[:80])

        for m in side.get(r["id"], []):
            if not m.get("url"):
                continue
            res["mat_checked"] += 1
            try:
                if nospace("") == "" and nospace(m["title"]) and \
                        nospace(m["title"]) in page_flat(fetch_text(m["url"])):
                    res["mat_ok"] += 1
                else:
                    bad.append(f"mat_title_not_in_page:{m['doc_id']}")
            except Exception as exc:  # noqa: BLE001
                bad.append(f"mat_fetch:{m['doc_id']}:{exc!r}"[:80])

        if bad:
            res["fails"].append({"id": r["id"], "title": r["provenance"]["title"], "why": bad})

    (CACHE / "s2_verify.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    n = max(1, res["total"])
    print("===== 复核 =====")
    print(f"样本 {res['total']}")
    for k in ("schema_ok", "len_ok", "addr_ok", "sign_ok", "verbatim_ok", "leak_ok"):
        print(f"  {k:<12} {res[k]:>3}/{res['total']}  {res[k]/n:.1%}")
    print(f"  材料标题可回溯 {res['mat_ok']}/{res['mat_checked']}")
    if res["fails"]:
        print("  不合格:", json.dumps(res["fails"], ensure_ascii=False)[:600])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", default="all", choices=("all", "index", "build", "verify"))
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()

    if args.stage == "verify":
        return stage_verify()

    pool = stage_index(refresh=(args.refresh or args.stage == "index"))
    if args.stage == "index":
        return 0

    print("[B] 抓正文 / 质量过滤 ...")
    docs = stage_fetch(pool)
    print(f"    可用公文 {len(docs)} 条（抓取 {STATS['articles_fetched']}）")

    print("[D] 外部源补充 ...")
    docs += stage_external()

    print("[F] 选取（超采样）...")
    chosen = select(docs)

    print("[C] 为候选挂参考材料 ...")
    stage_materials(chosen, pool)

    print("[G] 生成 context + 防泄漏校验（按配额回填）...")
    records, leak_stats, surplus = [], {"raw": 0, "strict": 0, "no_subject": 0}, 0
    filled = {w: 0 for w in QUOTA}
    for d in chosen:
        w = d["wenzhong"]
        if filled.get(w, 0) >= QUOTA.get(w, 0):
            surplus += 1
            continue
        ctx, met, mode = finalize_context(d)
        if mode == "fail":
            STATS["leak_dropped"].append({"title": d["title"], "url": d["url"],
                                          "gram8": met["gram8_leak"], "lcs": met["lcs_len"]})
            continue
        leak_stats[mode] = leak_stats.get(mode, 0) + 1
        if mode != "raw":
            STATS["leak_fixed"] += 1
        d["_leak"] = met
        filled[w] += 1
        records.append(make_record(len(records) + 1, d, ctx))
    picked_docs = [x for x in chosen if "_leak" in x]
    for w in QUOTA:
        if filled[w] < QUOTA[w]:
            print(f"    [G] {w} 仅 {filled[w]}/{QUOTA[w]}（防泄漏过滤后不足）")
    print(f"    超采样未用 {surplus} 条")

    out = DIR / "s2-eval-set-v1.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 材料溯源旁挂（评测集 schema 里不放 URL，审计用）
    side = {}
    for r, d in zip(records, picked_docs):
        side[r["id"]] = [{"doc_id": m["doc_id"], "title": m["title"],
                          "url": m.get("_url", ""), "pcode": m.get("_pcode", ""),
                          "role": m.get("_role", "")}
                         for m in d.get("materials", [])]
    (CACHE / "s2_materials.json").write_text(
        json.dumps(side, ensure_ascii=False, indent=1), encoding="utf-8")

    # 汇总
    from collections import Counter
    types = Counter(r["sub_scenario"] for r in records)
    orgs = Counter(r["provenance"]["puborg"] for r in records)
    cts = Counter((d.get("childtype") or "-") for d in picked_docs)
    STATS["records"] = len(records)
    STATS["types"] = dict(types)
    STATS["orgs"] = dict(orgs)
    STATS["childtypes"] = dict(cts)
    STATS["with_materials"] = sum(1 for r in records if r["input"]["documents"])
    STATS["leak_modes"] = leak_stats
    STATS["verbatim_ok"] = len(records)
    STATS["leak_ok"] = len(records)
    (CACHE / "s2_stats.json").write_text(
        json.dumps(STATS, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== 汇总 =====")
    print("样本:", len(records), "| 文种:", dict(types))
    print("机关:", dict(orgs))
    print("主题分类数:", len(cts), "| 有参考材料:", STATS["with_materials"])
    print("防泄漏处理:", leak_stats, "| 丢弃:", len(STATS["leak_dropped"]))
    print(f"写出 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
