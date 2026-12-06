# -*- coding: utf-8 -*-
"""W3-2 索引扩编 · 第 1 步：把 needs_corpus_add 依赖的官方文档抓正文、过质量门。

输入（只读）：
  _wp10_gold/citation-evidence.jsonl     tier=needs_corpus_add 的 56 行（47 个 id / 45 个 URL）
  _wp10_gold/fetched/                    上一轮抓好的 45 个页面缓存（html + txt）
  _wp10_gold/eval-100-set-v2.jsonl       只读 query/标题（不写）

输出（本目录）：
  corpus-additions.jsonl     新文档正文（一文档一行）
  additions-failures.jsonl   没过的（逐条写原因，不塞空壳）
  additions-manifest.json    45 URL → doc_id → evidence ids 映射 + 统计
  additions-fetch.log.jsonl  补抓记录（仅缺缓存的那几篇）

口径：
  * 正文抽取 = 页面 <title> 作标题 + 从标题行到「返回首页/扫一扫/国内政府网站导航」的正文段，
    去掉发布时间/来源/打印/分享/字号等 chrome（同 _cache/s1kb/build_corpus.py 的做法）。
  * 质量门（三者全过才算 completed）：
      1) 正文字符数 >= 200（去空白后也 >= 150，防止堆 chrome）
      2) gold snippet（citation-evidence 的 quote）在正文里按「去空白归一」逐字命中
      3) 标题与 URL 对得上：<title> 与金标 file 归一后一致/互含，且 URL 是 *.gov.cn 官方站
  * 不改 _cache/s1kb、_wp3_e194、_wp10_gold/eval-100-set-v2.jsonl。

用法：
  python _wp10_index/build_additions.py            # 全部重建
  python _wp10_index/build_additions.py --dry-run  # 只体检不落盘
  python _wp10_index/build_additions.py --refetch  # 忽略本地缓存强制重抓缺页
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import ssl
import sys
import time
import urllib.request
from pathlib import Path

S3 = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
GOLD = S3 / "_wp10_gold"
FETCHED = GOLD / "fetched"
NEW_FETCH = HERE / "fetched-new"

sys.path.insert(0, str(S3 / "_cache" / "s1kb"))
sys.path.insert(0, str(GOLD))

from kbtext import lines_of  # noqa: E402
import goldlib as G  # noqa: E402

MIN_CHARS = 200
MIN_CHARS_NOWS = 150
ADDED_BY = "index-expand(W3-2)"
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
MIN_GAP = 0.5  # 单站 >=0.5s
LAST_HIT: dict[str, float] = {}

# 页面 chrome / 导航行（不进正文）——只认「整行就是 chrome」的，避免误伤正文（如「登录网址：…」）
NAV_EXACT = re.compile(
    r"^(登录/注册|登录|注册|用户中心|支持IPV6|支持IPv6|搜索|首页|返回首页|返回顶部|"
    r"页面放大|页面缩小|语音播报|指读|默认|超大|大|中|小|打印|分享|分享：|分享:|"
    r"分享到|分享到：|分享到:|关闭|关闭窗口|扫一扫|微信扫一扫|字体大小|文字大小|"
    r"无障碍浏览|无障碍|简体版|繁体版|简体|繁体|关怀版|长者专区|English|EN|简|繁|"
    r"邮箱|个人中心|退出|网站首页|政务公开|网上办事|政民互动|专题专栏|招商引资|"
    r"政府领导|政府信息公开|网络问政|主题服务|政府数据|数据开放|数据发布|"
    r"政务新媒体|在线投稿|走进[\u4e00-\u9fa5]{2,8})$"
)
CHROME_PREFIX = re.compile(
    r"^(来源[：:]|信息来源[：:]|文章来源[：:]|发布时间[：:]|发布日期[：:]|发布机构[：:]|"
    r"成文日期[：:]|发文字号[：:]|浏览次数[：:]|阅读人次[：:]|访问次数[：:]|"
    r"【字体|字体大小|字体[：:]|字号[：:]|作者[：:]|责任编辑[：:]|标题[：:]|索引号[：:]|"
    r"文\s*号[：:]|主题分类[：:]|网站标识码[：:]|政府网站标识码[：:]|ICP备|欢迎访问|"
    r"当前位置[：:]?|扫一扫在手机打开当前页面|国内政府网站导航|网站地图|"
    r"主办单位[：:]?|承办单位[：:]?|版权所有|关于我们|联系我们|网站声明|Produced By|"
    r"分享到[：:]|分享至[：:]|打印本页|关闭窗口|微信里点“发现”|关联稿件[：:]?|"
    r"微信扫一扫|扫一扫[，,：:]|【字号|【打印|【关闭|【字体)"
)
CHROME_LINE = re.compile(f"(?:{NAV_EXACT.pattern})|(?:{CHROME_PREFIX.pattern})")
JUNK_LINE = re.compile(r"^[|｜/\\·•\s]*$|^[|｜]")
DATE_LINE = re.compile(r"^\d{4}[-/.年]\d{1,2}[-/.月]\d{1,2}日?(\s+\d{1,2}:\d{2}(:\d{2})?)?$")
URL_LINE = re.compile(r"^(https?://\S+|www\.[\w.-]+|[\w.-]+\.(gov\.cn|com|cn|org|net))/?$", re.I)
BREADCRUMB = re.compile(r"^[^。，；：？！\n]{1,40}[>＞][^。，；：？！\n]{0,40}$")
SITE_BANNER = re.compile(r"^[\u4e00-\u9fa5]{2,15}(人民政府|人民政府网|人民政府门户网站|政府网|人民政府办公室)$")
# 正文结束标记
TRAIL_RE = re.compile(
    r"^(返回首页|返回顶部|扫一扫在手机打开当前页面|国内政府网站导航|上一篇|下一篇|"
    r"相关阅读|推荐阅读|相关链接|关联文章|相关文章|相关附件|网站地图|主办单位|承办单位|"
    r"版权所有|【打印本页】|【关闭窗口】|网站声明|网站标识码|政府网站标识码|"
    r"Produced By|分享至|分享到|政策原文|返回列表|打印本页|关闭页面|"
    r"（责任编辑|责任编辑[：:])"
)
TIAO_LINE = re.compile(r"^第[一二三四五六七八九十百千万零〇两\d]{1,6}条")
# 正文起始的「结构行/成段正文」判据（用于剥掉页首导航条）
STRUCT_LINE = re.compile(
    r"^(第[一二三四五六七八九十百零〇\d]{1,6}[条章节编]|[一二三四五六七八九十]{1,3}、|"
    r"（[一二三四五六七八九十]{1,3}）|问\s*[：:]|答\s*[：:]|【)"
)
PUNCT = re.compile(r"[。，；：、？！,;:?!]")
# 公文标题行（不能当导航短标签剥掉：中华人民共和国国务院令 / 第 535 号 / …办法）
HEAD_LINE = re.compile(
    r"^(中华人民共和国|国务院|第\s*\d+\s*号$|[^\n]{2,40}(办法|规定|条例|通知|意见|方案|细则|公告|决定|规则)$)"
)
REG_SUFFIX = re.compile(r"(办法|规定|条例|实施细则|细则|法|通知|意见|方案|计划|纲要|规范|标准|决定|批复|公告|守则|准则)")


def is_page_chrome(s: str) -> bool:
    """整行就是页面 chrome / 导航 / 面包屑 / 域名条。"""
    return bool(
        CHROME_LINE.match(s)
        or JUNK_LINE.match(s)
        or DATE_LINE.match(s)
        or URL_LINE.match(s)
        or BREADCRUMB.match(s)
        or SITE_BANNER.match(s)
    )



# --------------------------------------------------------------------- 记录
def load_needs() -> list[dict]:
    rows = [json.loads(l) for l in (GOLD / "citation-evidence.jsonl").read_text("utf-8").splitlines() if l.strip()]
    return [r for r in rows if r.get("tier") == "needs_corpus_add"]


def load_fetch_log() -> dict[str, list[str]]:
    p = FETCHED / "_fetch_log.json"
    out: dict[str, list[str]] = {}
    if not p.exists():
        return out
    for e in json.loads(p.read_text("utf-8")):
        out.setdefault(e["url"], []).append(e["id"])
    return out


def build_registry(needs: list[dict]) -> list[dict]:
    """45 个 URL 去重（一 URL 一文档），带上所有依赖它的 evidence id。"""
    by_url: dict[str, dict] = {}
    for r in needs:
        u = r["source_url"]
        d = by_url.setdefault(
            u,
            {
                "url": u,
                "evidence_ids": [],
                "evidence_rows": 0,
                "file_titles": [],
                "doc_ids": [],
                "quotes": [],
                "page_substitute": [],
                "notes": [],
            },
        )
        d["evidence_ids"].append(r["id"])
        d["evidence_rows"] += 1
        if r.get("file") and r["file"] not in d["file_titles"]:
            d["file_titles"].append(r["file"])
        if r.get("doc_id") and r["doc_id"] not in d["doc_ids"]:
            d["doc_ids"].append(r["doc_id"])
        if r.get("quote"):
            d["quotes"].append(r["quote"])
        d["page_substitute"].append(bool(r.get("page_substitute")))
        if r.get("note") and r["note"] not in d["notes"]:
            d["notes"].append(r["note"])
    docs = sorted(by_url.values(), key=lambda x: x["url"])
    for i, d in enumerate(docs, 1):
        d["doc_id"] = f"w10-{i:03d}"
    return docs


# --------------------------------------------------------------------- 抓取
def fetch_official(url: str, refetch: bool = False) -> tuple[str, dict]:
    """抓官方页（带本地缓存 + 单站 >=0.5s 限速）。返回 (html, 记录)。"""
    NEW_FETCH.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(url.encode()).hexdigest()[:20]
    p = NEW_FETCH / f"{key}.html"
    meta_p = NEW_FETCH / f"{key}.json"
    if p.exists() and meta_p.exists() and not refetch:
        return p.read_text("utf-8", "ignore"), {**json.loads(meta_p.read_text("utf-8")), "cached": True}
    host = re.sub(r"^https?://([^/]+).*$", r"\1", url)
    now = time.time()
    gap = now - LAST_HIT.get(host, 0.0)
    if gap < MIN_GAP:
        time.sleep(MIN_GAP - gap)
    LAST_HIT[host] = time.time()
    last_err = ""
    for attempt in (1, 2):
        for verify in (True, False):
            try:
                ctx = ssl.create_default_context()
                if not verify:
                    ctx.check_hostname = False
                    ctx.verify_mode = ssl.CERT_NONE
                req = urllib.request.Request(url, headers=UA)
                with urllib.request.urlopen(req, timeout=40, context=ctx) as r:
                    blob = r.read()
                    status = r.status
                    enc = _sniff_enc(r.headers.get("Content-Type", ""), blob)
                txt = _decode(blob, enc)
                p.write_text(txt, encoding="utf-8")
                rec = {
                    "url": url,
                    "status": status,
                    "bytes": len(blob),
                    "chars": len(txt),
                    "ssl_verify": verify,
                    "attempt": attempt,
                    "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "cached": False,
                }
                meta_p.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
                return txt, rec
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
                if attempt == 1 and verify:
                    continue
        time.sleep(1.0)
    raise RuntimeError(f"fetch failed: {last_err}")


def _sniff_enc(ct: str, blob: bytes) -> str:
    m = re.search(r"charset=[\"']?([\w-]+)", ct, re.I)
    if m:
        return m.group(1).lower()
    m2 = re.search(rb"charset=[\"']?([\w-]+)", blob[:4000], re.I)
    if m2:
        return m2.group(1).decode("ascii", "ignore").lower()
    return "utf-8"


def _decode(blob: bytes, enc: str) -> str:
    for cand in (enc, "utf-8", "gb18030"):
        try:
            txt = blob.decode(cand, "ignore")
        except LookupError:
            continue
        if txt.count("\ufffd") <= max(3, len(txt) // 2000):
            return txt
    return blob.decode("gb18030", "ignore")


# --------------------------------------------------------------------- 抽取
def html_title(raw: str) -> str:
    """页面标题：优先 meta ArticleTitle / og:title（更具体），否则 <title>。"""
    t = ""
    for pat in (
        r"(?is)<meta[^>]+name=[\"']ArticleTitle[\"'][^>]+content=[\"']([^\"']+)[\"']",
        r"(?is)<meta[^>]+property=[\"']og:title[\"'][^>]+content=[\"']([^\"']+)[\"']",
    ):
        m = re.search(pat, raw)
        if m and m.group(1).strip():
            t = m.group(1)
            break
    if not t:
        m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
        t = m.group(1) if m else ""
    return re.sub(r"\s+", " ", t).strip()


def meta_url(raw: str) -> str:
    for pat in (
        r"(?is)<meta[^>]+name=[\"']Url[\"'][^>]+content=[\"']([^\"']+)[\"']",
        r"(?is)<link[^>]+rel=[\"']canonical[\"'][^>]+href=[\"']([^\"']+)[\"']",
        r"(?is)<meta[^>]+property=[\"']og:url[\"'][^>]+content=[\"']([^\"']+)[\"']",
    ):
        m = re.search(pat, raw)
        if m:
            return m.group(1).strip()
    return ""


def norm_page_url(u: str, host: str) -> str:
    """把 meta 里的相对 / 省略协议的 URL 补成绝对形式。"""
    u = (u or "").strip()
    if not u:
        return ""
    if u.startswith("//"):
        return "http:" + u
    if u.startswith("/"):
        return f"http://{host}{u}"
    if not re.match(r"^https?://", u, re.I):
        return "http://" + u
    return u


def _url_key(u: str) -> str:
    m = re.match(r"^https?://([^/]+)(.*)$", u.strip(), re.I)
    if not m:
        return u.strip().rstrip("/")
    host = m.group(1).lower()
    if host.startswith("www."):
        host = host[4:]
    return (host + m.group(2)).rstrip("/")


def _is_gov(host: str) -> bool:
    h = host.lower()
    return h == "gov.cn" or h.endswith(".gov.cn")


def _flat_offsets(lines: list[str]) -> tuple[str, list[int]]:
    joined, offs = "", []
    for ln in lines:
        offs.append(len(joined))
        joined += G.flat(ln)
    return joined, offs


def extract_body(raw: str, title: str, quotes: list[str], file_titles: list[str] | None = None) -> dict:
    """从整页文本流里切正文段：标题行 → 结束标记；anchor 用 gold snippet。"""
    lines = lines_of(raw)
    joined, offs = _flat_offsets(lines)
    import bisect

    # 1) 用最长的 quote 定位正文位置
    anchor_pos, anchor_qi = -1, ""
    for q in sorted(quotes, key=lambda s: -len(G.flat(s or ""))):
        fq = G.flat(q or "")
        if fq and fq in joined:
            anchor_pos, anchor_qi = joined.find(fq), q
            break
    if anchor_pos < 0:
        return {"ok": False, "reason": "quote_not_found", "lines": lines, "title": title}

    li = bisect.bisect_right(offs, anchor_pos) - 1
    flat_title = G.norm_title(title)
    # 2) 正文起点：锚点之前、最近一次标题行；找不到就退到上一条 chrome/导航之后
    start = None
    for i in range(li, max(-1, li - 120), -1):
        if flat_title and len(flat_title) >= 6 and G.norm_title(lines[i]) == flat_title:
            start = i
            break
    if start is None:
        for i in range(li, max(-1, li - 60), -1):
            if CHROME_LINE.match(lines[i].strip()):
                start = i + 1
                break
    if start is None:
        start = max(0, li - 12)

    # 3) 正文终点：锚点所在行之后的第一条尾随导航；没有就最多再取 150 行
    qe = li
    fq = G.flat(anchor_qi)
    seen = 0
    for i in range(li, len(lines)):
        seen += len(G.flat(lines[i]))
        qe = i
        if seen >= len(fq):
            break
    end = None
    for j in range(qe + 1, min(len(lines), qe + 151)):
        if TRAIL_RE.match(lines[j].strip()):
            end = j
            break
    if end is None:
        end = min(len(lines), qe + 60)

    # 4) 组装：丢 chrome / 页首导航 / 重复行
    raw_body: list[str] = []
    for ln in lines[start:end]:
        s = re.sub(r"\s+", " ", ln).strip()
        if s:
            raw_body.append(s)
    keep: list[str] = []
    skipping = True   # 页首导航阶段：标题重复行 + 导航词一直剥到第一段正文
    for s in raw_body:
        if is_page_chrome(s):
            continue
        if skipping:
            if G.norm_title(s) == flat_title:
                continue
            if len(s) < 14 and not PUNCT.search(s) and not STRUCT_LINE.match(s) and not HEAD_LINE.match(s):
                continue
            skipping = False
        if keep and s == keep[-1]:
            continue
        keep.append(s)
    # 正文开头的重复标题行去掉（标题已单独放第一行）
    while keep and G.norm_title(keep[0]) == flat_title:
        keep.pop(0)
    body = "\n".join(keep)
    text = (title + "\n" + body).strip() if body else ""
    return {
        "ok": True,
        "text": text,
        "lines": lines,
        "title": title,
        "quote": anchor_qi,
        "line_span": [start, end],
        "quote_line": li,
    }


def doc_type_of(text: str, title: str, file_titles: list[str]) -> str:
    n = sum(1 for ln in text.splitlines() if TIAO_LINE.match(ln.lstrip()))
    names = [title] + list(file_titles)
    looks_reg = any(REG_SUFFIX.search(G.norm_title(x) or "") for x in names if x)
    if re.search(r"[？?]\s*$", title or ""):
        looks_reg = False
    return "regulation" if (n >= 5 and looks_reg) else "qa_page"


def title_check(html_t: str, file_titles: list[str]) -> dict:
    nh = G.norm_title(html_t)
    best, best_why = 0.0, ""
    for ft in file_titles:
        nf = G.norm_title(ft)
        if not nf:
            continue
        if nh and nh == nf:
            best, best_why = 1.0, "title_eq"
        elif nh and nf and (nf in nh or nh in nf) and min(len(nf), len(nh)) >= 6:
            best, best_why = 0.9, "title_contains"
        else:
            from difflib import SequenceMatcher

            r = SequenceMatcher(None, nf, nh).ratio()
            if r > best:
                best, best_why = r, "fuzzy"
    return {"score": round(best, 3), "why": best_why, "html_title": html_t}


def url_check(url: str, raw: str) -> dict:
    host = re.sub(r"^https?://([^/]+).*$", r"\1", url)
    mu_raw = meta_url(raw)
    mu = norm_page_url(mu_raw, host)
    mu_eq = bool(mu) and _url_key(mu) == _url_key(url)
    gov = _is_gov(host)
    return {
        "host": host,
        "gov_cn": gov,
        "meta_url": mu_raw,
        "meta_url_norm": mu,
        "meta_url_eq": mu_eq,
        "ok": gov and (not mu or mu_eq),
    }


# --------------------------------------------------------------------- 主流程
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--refetch", action="store_true")
    args = ap.parse_args()

    needs = load_needs()
    flog = load_fetch_log()
    docs = build_registry(needs)
    print(f"[registry] needs rows={len(needs)} ids={len({r['id'] for r in needs})} urls/docs={len(docs)}", flush=True)

    out_rows, fails, fetch_recs = [], [], []
    for d in docs:
        url, doc_id = d["url"], d["doc_id"]
        cache_ids = flog.get(url, [])
        raw, src, frec = "", "", None
        if cache_ids:
            p = FETCHED / f"{cache_ids[0]}.html"
            if p.exists():
                raw = p.read_text("utf-8", "ignore")
                src = f"fetched-cache:{p.relative_to(S3).as_posix()}"
        if not raw:
            try:
                raw, frec = fetch_official(url, refetch=args.refetch)
                fetch_recs.append({"doc_id": doc_id, "url": url, **frec})
                src = f"live-fetch:{url}"
            except Exception as exc:  # noqa: BLE001
                fails.append(
                    {
                        "doc_id": doc_id,
                        "url": url,
                        "evidence_ids": d["evidence_ids"],
                        "parse_status": "fetch_failed",
                        "reason": f"{type(exc).__name__}: {exc}",
                    }
                )
                print(f"[{doc_id}] FETCH FAIL {url}", flush=True)
                continue

        title = html_title(raw) or (d["file_titles"][0] if d["file_titles"] else "")
        ex = extract_body(raw, title, d["quotes"], d["file_titles"])
        if not ex["ok"]:
            fails.append(
                {
                    "doc_id": doc_id,
                    "url": url,
                    "evidence_ids": d["evidence_ids"],
                    "parse_status": "quote_not_found",
                    "reason": "gold snippet 在抽取正文里没命中（页面可能改版/JS 渲染）",
                    "raw_chars": len(raw),
                }
            )
            print(f"[{doc_id}] QUOTE MISS {url}", flush=True)
            continue

        text = ex["text"]
        chars = len(text)
        chars_nows = len(G.flat(text))
        tc = title_check(title, d["file_titles"])
        uc = url_check(url, raw)
        quote_ok = all(G.flat(q) in G.flat(text) for q in d["quotes"])
        dt = doc_type_of(text, title, d["file_titles"])

        status = "completed"
        reason = ""
        if chars < MIN_CHARS or chars_nows < MIN_CHARS_NOWS:
            status, reason = "too_short", f"正文过短：chars={chars} nows={chars_nows} < {MIN_CHARS}"
        elif not quote_ok:
            status, reason = "quote_mismatch", "gold snippet 未全部在正文命中"
        elif tc["score"] < 0.85:
            status, reason = "title_mismatch", f"标题对不上：html={title!r} file={d['file_titles']!r}"
        elif not uc["ok"]:
            status, reason = "url_mismatch", f"URL 非 *.gov.cn 或 meta Url 不符：{uc}"

        rec = {
            "doc_id": doc_id,
            "doc_type": dt,
            "title": title,
            "url": url,
            "source": src,
            "parse_status": status,
            "text": text if status == "completed" else "",
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest() if status == "completed" else "",
            "added_by": ADDED_BY,
            # --- 质检附加信息 ---
            "chars": chars,
            "chars_nows": chars_nows,
            "evidence_ids": d["evidence_ids"],
            "evidence_rows": d["evidence_rows"],
            "replaces_titles": d["file_titles"],
            "page_substitute_all": all(d["page_substitute"]),
            "title_check": tc,
            "url_check": uc,
            "quote_hits": len(d["quotes"]) if quote_ok else 0,
            "quote_total": len(d["quotes"]),
            "line_span": ex["line_span"],
        }
        if status == "completed":
            out_rows.append(rec)
            print(f"[{doc_id}] OK {dt} chars={chars} title={title[:40]}", flush=True)
        else:
            fails.append(rec)
            print(f"[{doc_id}] FAIL {status} chars={chars} {reason}", flush=True)

    stats = {
        "needs_rows": len(needs),
        "needs_ids": len({r["id"] for r in needs}),
        "urls": len(docs),
        "completed": len(out_rows),
        "failed": len(fails),
        "doc_types": {},
        "chars_total": sum(r["chars"] for r in out_rows),
        "live_fetched": len(fetch_recs),
        "cached_reused": len(out_rows) + len([f for f in fails if f.get("parse_status") != "fetch_failed"]) - len(fetch_recs),
        "built_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "source_rule": "official:*.gov.cn；正文=标题+正文段（去chrome）；质量门 chars>=200 & snippet逐字命中 & 标题/URL 对得上",
    }
    for r in out_rows:
        stats["doc_types"][r["doc_type"]] = stats["doc_types"].get(r["doc_type"], 0) + 1
    print(json.dumps(stats, ensure_ascii=False, indent=1), flush=True)

    if args.dry_run:
        print("[dry-run] 不落盘", flush=True)
        return 0

    with (HERE / "corpus-additions.jsonl").open("w", encoding="utf-8") as f:
        for r in out_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with (HERE / "additions-failures.jsonl").open("w", encoding="utf-8") as f:
        for r in fails:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with (HERE / "additions-fetch.log.jsonl").open("w", encoding="utf-8") as f:
        for r in fetch_recs:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    manifest = {
        "generated_at": stats["built_at"],
        "rule": stats["source_rule"],
        "stats": stats,
        "docs": [
            {
                "doc_id": d["doc_id"],
                "url": d["url"],
                "evidence_ids": sorted(set(d["evidence_ids"])),
                "evidence_rows": d["evidence_rows"],
                "file_titles": d["file_titles"],
                "fetched_cache": flog.get(d["url"], []),
            }
            for d in docs
        ],
    }
    (HERE / "additions-manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    print(f"[write] corpus-additions.jsonl n={len(out_rows)} fails={len(fails)}", flush=True)
    return 0 if not fails else 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
