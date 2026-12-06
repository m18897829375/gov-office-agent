# -*- coding: utf-8 -*-
"""S3「会议纪要」评测集扩样采集器（52 → 70+）。

两种可配对形态，均要求「议题材料（input）」与「该议题议定事项/纪要（gold）」都来自
政府公开页面且各自有独立 URL：

  A. chiping（山东聊城茌平区）
     常务会议页 `channel_x_0_5764/doc_*.html`：按「（一）（二）…听取了…的汇报」分条给出
     该议题议定事项（gold）；
     议题解读页 `channel_x_0_18277/doc_*.html`：同一场会议的“<议题名>”议题解读
     （材料侧，正文含背景/决定/措施，带索引号与发布单位）。
     两侧以「YYYY年度第N次」对齐，议题名做相似度校验。

  B. lixia（山东济南历下区）
     常务会议内容页 `channel_...338e/doc_*.html`：按「一、二、…」给出该议题审议情况与
     议定要求（gold），页内“相关文章”直接挂出该会议的议题解读链接；
     议题解读页 `channel_...3398/doc_*.html`：区直部门对会议议题的汇报式解读
     （“现请区消防救援大队…汇报对会议议题进行如下解读”“现将…汇报如下”）。
     两侧以页内链接锚定，议题名做相似度校验。

用法：
  python s3_topup_collect.py                # 只采集，写 _cache/s3top/pairs-topup.jsonl
  python s3_topup_collect.py --append       # 采集后追加进 s3-eval-set-v2.jsonl（幂等）
  python s3_topup_collect.py --append --verify   # 追加前对两侧 URL 重新发请求校验 200
"""
import argparse
import hashlib
import html
import json
import re
import sys
import time
import urllib.request
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urljoin

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "s3top"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}
SLEEP = 0.5          # 单站请求最小间隔
_score_log = {"req": 0}


# ---------------------------------------------------------------- 抓取

def get(url: str, refresh: bool = False) -> str:
    key = hashlib.sha1(url.encode()).hexdigest()[:20] + ".html"
    p = CACHE / key
    if p.exists() and not refresh:
        return p.read_text("utf-8", errors="ignore")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        blob = r.read()
    time.sleep(SLEEP)
    txt = None
    for enc in ("utf-8", "gb18030"):
        try:
            txt = blob.decode(enc)
            break
        except Exception:  # noqa: BLE001
            pass
    txt = txt if txt is not None else blob.decode("utf-8", "ignore")
    p.write_text(txt, encoding="utf-8")
    return txt


def http_status(url: str) -> int:
    req = urllib.request.Request(url, headers=UA, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=40) as r:
            r.read(2000)
            st = r.status
    except urllib.error.HTTPError as e:  # noqa: PERF203
        st = e.code
    time.sleep(SLEEP)
    return st


# ---------------------------------------------------------------- 文本

NAV = re.compile(
    r"^(首页|政务公开|政务服务|政民互动|走进|新闻中心|专题|公开|服务|县情|互动|数据开放|"
    r"网站地图|返回首页|无障碍.*|长者.*|简体.*|繁体.*|打印本页|关闭本页|分享到.*|"
    r"扫码使用手机.*|【打印本页】|【分享】|【关闭本页】|字号.*|[大中小]{1,3}|浏览次数.*|"
    r"当前位置.*|首页 ?>.+|.*人民政府$|.*人民政府办公室$|主办.*|承办.*|地址[:：].*|"
    r"邮编[:：].*|网站标识码.*|鲁ICP备.*|鲁公网安备.*|Copyright.*|电话[:：].*)$"
)
FOOT = re.compile(r"(参加会议的有|列席会议的有|缺\s*席[:：]|出\s*席[:：]|参加人员|"
                  r"一图读懂|图文解读：|议题解读：|【茌平区融媒体中心】|媒体解读|"
                  r"扫码使用手机|打印本页|相关文章|相关链接|内容保障)")


def body_lines(raw: str) -> list[str]:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|td)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


def meta(raw: str, name: str) -> str:
    m = re.search(r'<meta\s+name="%s"\s+content="([^"]*)"' % name, raw)
    return m.group(1).strip() if m else ""


def squash(s: str) -> str:
    return re.sub(r"\s+", "", s)


def contiguous_hit(page_text: str, gold: str) -> bool:
    """金标必须能在正文里逐字命中（忽略空白与换行）。"""
    parts = [squash(x) for x in gold.splitlines() if squash(x)]
    if not parts:
        return False
    return "".join(parts) in squash(page_text)


def norm_topic(s: str) -> str:
    s = s.strip()
    # 页面偶发重复整句标题（“X…汇报X…汇报”），先折叠
    h = len(s) // 2
    if len(s) % 2 == 0 and s[:h] == s[h:]:
        s = s[:h]
    # 「传达了…精神，听取了区XX局关于X的汇报」→ 只留议题名
    if re.match(r"^(听取|传达|研究|审议|学习|专题)", s) and "关于" in s:
        s = s[s.index("关于"):]
    s = re.sub(r"^(研究|关于|听取|传达|审议|学习)+", "", s)
    s = re.sub(r"(的议题解读|议题解读|的汇报|有关情况|情况|的起草情况|起草情况|的说明|"
               r"编制情况|有关工作情况|工作情况的汇报)+$", "", s)
    s = re.sub(r"[《》「」（）()\s、，。：:；;“”\"'．.\-—_]", "", s)
    return s


def sim(a: str, b: str) -> float:
    na, nb = norm_topic(a), norm_topic(b)
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


ORG = re.compile(r"(?<![\u4e00-\u9fa5])((?:区|县|市)[\u4e00-\u9fa5]{1,14}?"
                 r"(?:局|委员会|办公室|中心|大队|院|部|支队))")


def find_org(title: str) -> str:
    m = re.search(r"听取了?\s*((?:区|县|市)[\u4e00-\u9fa5]{1,14}?(?:局|委员会|办公室|中心|大队|院|部))", title)
    if m:
        return m.group(1)
    m = ORG.search(title)
    return m.group(1) if m else ""


# ---------------------------------------------------------------- 茌平

CP = "http://www.chiping.gov.cn"
CP_MEET = CP + "/channel_x_0_5764/"
CP_INTERP = CP + "/channel_x_0_18277/"
MEET_HEAD = re.compile(r"^（([一二三四五六七八九十]{1,3})）\s*(.+)$")


def cp_list(channel: str, pages: int) -> list[dict]:
    out, seen = [], set()
    for pg in range(1, pages + 1):
        url = channel if pg == 1 else f"{channel}?page={pg}"
        try:
            raw = get(url)
        except Exception as exc:  # noqa: BLE001
            print(f"      [ERR] {url} {exc!r}")
            break
        items = []
        for href, text in re.findall(
                r'<a[^>]+href="([^"]*channel_x_0_\d+/doc_[0-9a-f]+\.html)"[^>]*>(.*?)</a>', raw, re.S):
            t = html.unescape(re.sub("<[^>]+>", "", text)).strip()
            if not t or href in seen:
                continue
            seen.add(href)
            items.append({"url": href if href.startswith("http") else CP + href, "title": t})
        if not items:
            break
        out.extend(items)
    return out


def parse_cp_meeting(url: str) -> dict:
    raw = get(url)
    lines = body_lines(raw)
    txt = "\n".join(lines)
    pub = meta(raw, "PubDate")[:10]
    mdate, mtitle = "", ""
    for ln in lines:
        m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日[，,].{0,60}主持召开", ln)
        if m:
            mdate = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
            break
    mt = re.search(r"(\d{4})年度第([一二三四五六七八九十百零\d]+)次(?:区)?政府常务会议", txt)
    mtitle = mt.group(0) if mt else meta(raw, "ArticleTitle")

    topics, cur = [], None
    for ln in lines:
        if FOOT.search(ln) and not MEET_HEAD.match(ln):
            cur = None
            continue
        h = MEET_HEAD.match(ln)
        if h and len(ln) < 220:
            if cur:
                topics.append(cur)
            cur = {"title": h.group(2).strip(), "head": ln.strip(), "lines": []}
            continue
        if cur is not None:
            cur["lines"].append(ln)
    if cur:
        topics.append(cur)

    out = []
    for t in topics:
        body = [x for x in t["lines"] if not NAV.match(x)]
        body = [x for x in body if len(x) > 12]
        if not body:
            continue
        # gold 与页面逐字一致：分条标题行 + 该条议定事项正文
        gold = "\n".join([t["head"]] + body)
        out.append({"title": t["title"], "gold": gold})
    return {"url": url, "pub": pub, "meeting_date": mdate, "meeting_no": mtitle,
            "title": meta(raw, "ArticleTitle"), "topics": out, "page_text": txt}


def parse_cp_interp(url: str) -> dict:
    raw = get(url)
    lines = body_lines(raw)
    txt = "\n".join(lines)
    pub = meta(raw, "PubDate")[:10]
    mk = list(re.finditer(r"(\d{4})年度第([一二三四五六七八九十百零\d]+)次(?:区)?政府常务会议“([^”]{2,80})”议题解读", txt))
    topics = []
    for i, m in enumerate(mk):
        end = mk[i + 1].start() if i + 1 < len(mk) else len(txt)
        seg = txt[m.end():end]
        seg_lines = [ln for ln in seg.splitlines() if ln.strip()]
        stop = len(seg_lines)
        for j, ln in enumerate(seg_lines):
            if FOOT.search(ln):
                stop = j
                break
        body = [ln for ln in seg_lines[:stop] if not NAV.match(ln) and len(ln) > 15]
        topics.append({"topic": m.group(3).strip(), "body": "\n".join(body),
                       "meeting_key": (m.group(1), m.group(2))})
    return {"url": url, "pub": pub, "title": meta(raw, "ArticleTitle"), "topics": topics}


def collect_chiping(pages: int) -> list[dict]:
    print("[chiping] 栏目列表 ...")
    meets = cp_list(CP_MEET, pages)
    interps = cp_list(CP_INTERP, pages)
    print(f"      常务会议 {len(meets)} 篇 / 议题解读 {len(interps)} 篇")

    md = {}
    for it in meets:
        m = re.search(r"(\d{4})年度第([一二三四五六七八九十百零\d]+)次", it["title"])
        if not m:
            continue
        md[(m.group(1), m.group(2))] = it["url"]
    print(f"      会议编号索引 {len(md)} 场")

    pairs = []
    for it in interps:
        keym = re.search(r"(\d{4})年度第([一二三四五六七八九十百零\d]+)次", it["title"])
        if not keym or (keym.group(1), keym.group(2)) not in md:
            continue
        murl = md[(keym.group(1), keym.group(2))]
        try:
            mdoc = parse_cp_meeting(murl)
            idoc = parse_cp_interp(it["url"])
        except Exception as exc:  # noqa: BLE001
            print(f"      [ERR] {it['url']} {exc!r}")
            continue
        if not mdoc["topics"]:
            continue
        gap = None
        if mdoc["meeting_date"] and idoc["pub"]:
            gap = (time.mktime(time.strptime(idoc["pub"], "%Y-%m-%d"))
                   - time.mktime(time.strptime(mdoc["meeting_date"], "%Y-%m-%d"))) / 86400
            gap = int(round(gap))
        for t in idoc["topics"]:
            if len(t["body"]) < 150:
                continue
            best = max(mdoc["topics"], key=lambda x: sim(t["topic"], x["title"]))
            s = sim(t["topic"], best["title"])
            pairs.append({
                "origin": "chiping", "district": "山东省聊城市茌平区", "abbr": "cp",
                "meeting_no": mdoc["meeting_no"], "meeting_date": mdoc["meeting_date"],
                "meeting_pub": mdoc["pub"], "input_date": idoc["pub"], "date_gap_days": gap,
                "topic_title": best["title"], "input_title": t["topic"],
                "input_text": t["body"], "gold_text": best["gold"],
                "match_score": round(s, 3),
                "meeting_url": murl, "input_url": it["url"],
                "material_kind": "web_interpretation",
                "page_text": mdoc["page_text"],
                "org": find_org(best["title"]),
            })
    return pairs


# ---------------------------------------------------------------- 历下

LX = "http://www.lixia.gov.cn"
# 会议内容页（channel_63899afb375991828262338e）无静态列表，接口需鉴权；
# 这里用检索确认过的会议页作为种子，页内“相关文章”给出该会议全部议题解读链接。
LX_SEEDS = [
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afb375991828262338e/doc_659c986cf1e3e44e57f2ffd8.html",
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afb375991828262338e/doc_6aec300b032583cd53ad20d7.html",
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afb375991828262338e/doc_6aed47a0887c1a3714ad1ef4.html",
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afb375991828262338e/doc_6af580686a9f11ea4e8324be.html",
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afb375991828262338e/doc_6afbc557568cd36851ad2295.html",
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afb375991828262338e/doc_64802b9475994af38b5f04e2.html",
    # 图文回放页：页内挂同场会议「常务会议内容」链接，采集时自动改跳
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afc37599182826233a0/doc_68b8f35202330bf33cef1f62.html",
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afc37599182826233a0/doc_68b8e8157604e23f58ef1f98.html",
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afc37599182826233a0/doc_68b8f3ff51bca1efa3d8c137.html",
    # 议题解读页：页内挂同场会议链接，采集时同样自动改跳
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afc3759918282623398/doc_68b12285435f9554d1d8c023.html",
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afc3759918282623398/doc_67491e2da111ace3061d471b.html",
    LX + "/gongkai/site_lixiaqulxqrmzfbgsb/channel_63899afc3759918282623398/doc_68b121c130b210add1d8c070.html",
]


def resolve_lx(url: str) -> str:
    """图文回放页 / 议题解读页 → 同场会议的「常务会议内容」页。"""
    raw = get(url)
    if "63899afb" in url and "图文回放" not in meta(raw, "ArticleTitle"):
        return url
    for href, text in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', raw, re.S):
        t = html.unescape(re.sub("<[^>]+>", "", text)).strip()
        if re.search(r"历下区政府召开第.+?次常务会议", t) and "63899afb" in href:
            return href if href.startswith("http") else LX + href
    return url


LX_HEAD = re.compile(r"^([一二三四五六七八九十]{1,3})、\s*(.+)$")
LX_HEAD2 = re.compile(r"^(\d{1,2})[.．、]\s*(.+)$")
LX_SINGLE = re.compile(r"^关于.{4,}的(汇报|情况|报告|说明|方案)[。]?$")
LX_STOP = re.compile(r"^(扫码使用手机|【打印本页】|【分享】|【关闭本页】|相关文章|相关链接|"
                     r"图片解读：|图文回放：|区政府常务会议议题解读：|议题解读：|"
                     r"【[^】]*列席】历下区政府召开|历下区政府召开第.+次常务会议|"
                     r"济南市历下区人民政府关于印发|【今日历下】)")


def parse_lx_meeting(url: str) -> dict:
    raw = get(url)
    lines = body_lines(raw)
    txt = "\n".join(lines)
    pub = meta(raw, "PubDate")[:10]
    title = meta(raw, "ArticleTitle")

    mdate = ""
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日.{0,40}主持召开", txt)
    if m:
        mdate = f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    else:
        m2 = re.search(r"(\d{1,2})月(\d{1,2})日.{0,40}主持召开", txt)
        if m2 and pub[:4]:
            mdate = f"{pub[:4]}-{int(m2.group(1)):02d}-{int(m2.group(2)):02d}"

    idx_date = next((i for i, ln in enumerate(lines) if "主持召开" in ln), None)
    stop = next((i for i, ln in enumerate(lines) if ln.startswith("会议还研究了") or
                 FOOT.search(ln) or ln.startswith("扫码使用手机")), len(lines))

    def heads(start: int, end: int, pats):
        res = []
        for i in range(start, min(end, len(lines))):
            for p in pats:
                h = p.match(lines[i])
                if h and 5 < len(lines[i]) < 220:
                    res.append((i, h.group(2).strip()))
                    break
        return res

    out = []
    if idx_date is not None:
        sec = heads(idx_date + 1, stop, [LX_HEAD]) or heads(idx_date + 1, stop, [LX_HEAD2])
        if sec:
            for k, (i, ttl) in enumerate(sec):
                end = sec[k + 1][0] if k + 1 < len(sec) else stop
                body = [x for x in lines[i + 1:end] if not NAV.match(x) and len(x) > 15]
                if body:
                    out.append({"title": ttl, "gold": "\n".join(body)})
        else:
            # 无正文分条：议题名取页首清单，正文取会后叙述（仅单议题时成立）
            listed = heads(0, idx_date, [LX_HEAD2, LX_HEAD]) or [
                (i, ln.rstrip("。")) for i, ln in enumerate(lines[:idx_date]) if LX_SINGLE.match(ln)]
            if len(listed) == 1:
                body = [x for x in lines[idx_date + 1:stop] if not NAV.match(x) and len(x) > 15]
                if body:
                    out.append({"title": listed[0][1], "gold": "\n".join(body)})

    links = []
    for href, text in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', raw, re.S):
        t = html.unescape(re.sub("<[^>]+>", "", text)).strip()
        if "议题解读" in t and "/doc_" in href and "channel_63899afc" in href:
            links.append({"url": href if href.startswith("http") else LX + href,
                          "title": t.split("：", 1)[-1].strip()})
    return {"url": url, "pub": pub, "title": title, "meeting_date": mdate,
            "topics": out, "links": links, "page_text": txt}


def lx_input_text(lines: list[str], title: str) -> str:
    """取历下「议题解读」正文：跳过页标题/文档标题，遇页脚即停。"""
    key = title[:10]
    idxs = [i for i, ln in enumerate(lines) if "议题解读" in ln and key in ln]
    start = (idxs[-1] + 1) if idxs else 0
    out = []
    for ln in lines[start:]:
        if LX_STOP.match(ln):
            break
        if NAV.match(ln) or len(ln) < 20:
            continue
        if ln in ("打印整页", "打印内容") or ln.startswith("为方便大家更好的理解") and len(ln) < 60:
            continue
        out.append(ln)
    return "\n".join(out)


def collect_lixia() -> list[dict]:
    print("[lixia] 种子会议页 ...")
    pairs = []
    for seed in LX_SEEDS:
        try:
            seed = resolve_lx(seed)
            mdoc = parse_lx_meeting(seed)
        except Exception as exc:  # noqa: BLE001
            print(f"      [ERR] {seed} {exc!r}")
            continue
        print(f"      {mdoc['title'][:34]} topics={len(mdoc['topics'])} 解读={len(mdoc['links'])}")
        for lk in mdoc["links"]:
            try:
                raw = get(lk["url"])
            except Exception as exc:  # noqa: BLE001
                print(f"      [ERR] {lk['url']} {exc!r}")
                continue
            lines = body_lines(raw)
            txt = "\n".join(lines)
            pub = meta(raw, "PubDate")[:10]
            # 材料正文：去掉页标题/索引号/解读开场白与页脚相关文章
            text = lx_input_text(lines, lk["title"])
            if len(text) < 150 or not mdoc["topics"]:
                continue
            best = max(mdoc["topics"], key=lambda x: sim(lk["title"], x["title"]))
            s = sim(lk["title"], best["title"])
            gap = None
            if mdoc["meeting_date"] and pub:
                gap = (time.mktime(time.strptime(pub, "%Y-%m-%d"))
                       - time.mktime(time.strptime(mdoc["meeting_date"], "%Y-%m-%d"))) / 86400
                gap = int(round(gap))
            pairs.append({
                "origin": "lixia", "district": "山东省济南市历下区", "abbr": "lx",
                "meeting_no": (re.search(r"第(\d+届\d+次)常务会议", mdoc["title"]) or
                               re.search(r"第(\d+届\d+次)", mdoc["title"])).group(1)
                if re.search(r"第\d+届\d+次", mdoc["title"]) else mdoc["title"],
                "meeting_date": mdoc["meeting_date"], "meeting_pub": mdoc["pub"],
                "input_date": pub, "date_gap_days": gap,
                "topic_title": best["title"], "input_title": lk["title"],
                "input_text": text, "gold_text": best["gold"],
                "match_score": round(s, 3),
                "meeting_url": seed, "input_url": lk["url"],
                "material_kind": "web_interpretation",
                "page_text": mdoc["page_text"],
                "org": find_org(lk["title"]) or (re.search(
                    r"现请\s*((?:区|市)[\u4e00-\u9fa5]{1,14}?(?:局|委员会|办公室|中心|大队|院|部))", txt).group(1)
                    if re.search(r"现请\s*((?:区|市)[\u4e00-\u9fa5]{1,14}?(?:局|委员会|办公室|中心|大队|院|部))", txt) else ""),
            })
    return pairs


# ---------------------------------------------------------------- 山亭

ST = "http://www.shanting.gov.cn"
ST_COL = ST + "/zwgk/zwgkzt/qzfhyzt/cwhy/"


def st_date(raw: str, name: str) -> str:
    m = re.search(name + r"[:：]\s*(\d{4})年(\d{1,2})月(\d{1,2})日", "\n".join(body_lines(raw)))
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else ""


def collect_shanting() -> list[dict]:
    print("[shanting] 议题解读栏目 ...")
    try:
        raw = get(ST_COL)
    except Exception as exc:  # noqa: BLE001
        print(f"      [ERR] {ST_COL} {exc!r}")
        return []
    items, seen = [], set()
    for href, text in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', raw, re.S):
        t = html.unescape(re.sub("<[^>]+>", "", text)).strip()
        if "【议题解读】" in t and href not in seen:
            seen.add(href)
            items.append({"url": href if href.startswith("http") else ST + "/zwgk/zwgkzt/qzfhyzt/cwhy/" + href,
                          "title": t})
    print(f"      议题解读 {len(items)} 篇")

    pairs = []
    for it in items:
        try:
            iraw = get(it["url"])
        except Exception as exc:  # noqa: BLE001
            print(f"      [ERR] {it['url']} {exc!r}")
            continue
        ititle = meta(iraw, "ArticleTitle") or it["title"]
        ipub = meta(iraw, "PubDate")[:10] or st_date(iraw, "成文时间")
        # 议题名：《X》 优先，否则「关于X的解读」
        nm = re.search(r"关于(《[^》]{2,60}》)的解读", ititle) or re.search(r"关于(.{4,60}?)的解读", ititle)
        if not nm:
            continue
        topic_in = nm.group(1)
        mt = None
        for href, text in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', iraw, re.S):
            t = html.unescape(re.sub("<[^>]+>", "", text)).strip()
            if "常务会议" in t and "次" in t and href.endswith(".html"):
                mt = urljoin(it["url"], href)
                break
        if not mt:
            continue
        try:
            mraw = get(mt)
        except Exception as exc:  # noqa: BLE001
            print(f"      [ERR] {mt} {exc!r}")
            continue
        mlines = body_lines(mraw)
        mdate = st_date(mraw, "成文时间")
        if not mdate:
            m0 = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", meta(mraw, "PubDate"))
            if m0:
                mdate = f"{m0.group(1)}-{int(m0.group(2)):02d}-{int(m0.group(3)):02d}"
        m = re.search(r"(\d{1,2})月(\d{1,2})日[，,].{0,40}主持召开", "\n".join(mlines))
        if m and mdate:
            mdate = f"{mdate[:4]}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"

        # 会议纪要段落：每段以「会议…」起首，段内的《X》或「关于X…」即议题名
        best, best_s = None, 0.0
        for ln in mlines:
            if not ln.startswith("会议") or len(ln) < 40:
                continue
            cand = ""
            q = re.search(r"《[^》]{2,60}》", ln)
            if q:
                cand = q.group(0)
            else:
                c2 = re.search(r"^会议(?:听取|研究审议|审议|传达学习|传达|听取审议)了?(?:.{0,20}?关于)?(.{4,40}?)[。，]", ln)
                if c2:
                    cand = c2.group(1)
            if not cand:
                continue
            s = sim(topic_in, cand)
            if s > best_s:
                best, best_s = (cand, ln), s
        if not best or best_s < 0.55:
            continue
        ipub_d = ipub
        gap = None
        if mdate and ipub_d:
            gap = (time.mktime(time.strptime(ipub_d, "%Y-%m-%d"))
                   - time.mktime(time.strptime(mdate, "%Y-%m-%d"))) / 86400
            gap = int(round(gap))
        body = [ln for ln in body_lines(iraw) if not NAV.match(ln)]
        # 材料正文：去掉标题行与元数据，取「解读如下」之后的正文
        try:
            k = next(i for i, ln in enumerate(body) if "解读如下" in ln)
            body = body[k + 1:]
        except StopIteration:
            body = body
        body = [ln for ln in body if len(ln) > 15 and not FOOT.search(ln)]
        text = "\n".join(body)
        if len(text) < 200:
            continue
        pairs.append({
            "origin": "shanting", "district": "山东省枣庄市山亭区", "abbr": "st",
            "meeting_no": (re.search(r"第[一二三四五六七八九十百零\d]+次", meta(mraw, "ArticleTitle")) or
                           re.search(r"第[一二三四五六七八九十百零\d]+次", mt)).group(0),
            "meeting_date": mdate, "meeting_pub": meta(mraw, "PubDate")[:10],
            "input_date": ipub_d, "date_gap_days": gap,
            "topic_title": best[0], "input_title": ititle,
            "input_text": text, "gold_text": best[1],
            "match_score": round(best_s, 3),
            "meeting_url": mt, "input_url": it["url"],
            "material_kind": "web_interpretation",
            "page_text": "\n".join(mlines),
            "org": find_org(best[1]),
        })
    return pairs


# ---------------------------------------------------------------- 校验 / 落库

def accept(p: dict, threshold: float) -> tuple[bool, str]:
    if p["match_score"] is None or p["match_score"] < threshold:
        return False, f"议题名相似度 {p['match_score']} < {threshold}"
    if p["date_gap_days"] is None:
        return False, "缺日期"
    if abs(p["date_gap_days"]) > 7:
        return False, f"日期差 {p['date_gap_days']} 天 > 7"
    if not contiguous_hit(p["page_text"], p["gold_text"]):
        return False, "金标未逐字命中"
    if len(p["gold_text"]) < 120:
        return False, f"金标过短 {len(p['gold_text'])}"
    if len(p["input_text"]) < 200:
        return False, f"材料过短 {len(p['input_text'])}"
    return True, ""


def dedupe(pairs: list[dict]) -> list[dict]:
    seen, out = set(), []
    for p in sorted(pairs, key=lambda x: (-x["match_score"], x["meeting_date"]), reverse=False):
        k = (p["meeting_url"], p["input_url"])
        if k in seen:
            continue
        seen.add(k)
        out.append(p)
    return out


def clean_title(t: str) -> str:
    t = t.strip().rstrip("。")
    h = len(t) // 2
    if len(t) % 2 == 0 and t[:h] == t[h:]:
        t = t[:h]
    return t


def to_record(p: dict, idx: int) -> dict:
    n = len(p["input_text"])
    diff = "easy" if n < 1500 else ("medium" if n < 3500 else "hard")
    gold = p["gold_text"]
    has_decide = bool(re.search(r"会议(确定|原则同意)", gold))
    req = (["会议确定（或会议原则同意）"] if has_decide else ["会议结论（会议要求/强调/决定）"]) + \
          ["责任单位或牵头单位", "分条表述的工作要求"]
    return {
        "id": f"s3-{p['abbr']}-{idx:04d}",
        "scenario": "minutes",
        "sub_scenario": "常务会议议题纪要",
        "difficulty": diff,
        "risk": "low",
        "input": {
            "documents": [{
                "doc_id": f"{p['abbr']}-{p['meeting_no']}-{idx}",
                "title": clean_title(p["input_title"]),
                "text": p["input_text"],
                "source": "real_public",
            }],
            "context": f"区政府常务会议材料，汇报单位：{p['org'] or '未标注'}；会议编号：{p['meeting_no']}",
            "raw_chars": n,
            "material_kind": p["material_kind"],
        },
        "query": "根据下面这份上会汇报材料，起草该议题提交区政府常务会议审议后的会议纪要（议定事项部分）。"
                 "要求：先写会议结论，再分条写会议要求；只使用材料中的事实，不得编造未出现的单位、数字和时限。",
        "expected": {
            "output_type": "text",
            "gold_answer": gold,
            "required_elements": req,
        },
        "real_level": "L0",
        "provenance": {
            "district": p["district"],
            "meeting_no": p["meeting_no"],
            "meeting_date": p["meeting_date"],
            "input_date": p["input_date"],
            "date_gap_days": p["date_gap_days"],
            "match_score": p["match_score"],
            "meeting_url": p["meeting_url"],
            "input_url": p["input_url"],
        },
        "split": "dev" if idx % 6 == 0 else "test",
        "origin": p["origin"],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--append", action="store_true")
    ap.add_argument("--verify", action="store_true")
    ap.add_argument("--pages", type=int, default=4)
    ap.add_argument("--threshold", type=float, default=0.55)
    ap.add_argument("--max", type=int, default=24)
    args = ap.parse_args()

    raw_pairs = collect_chiping(args.pages) + collect_lixia() + collect_shanting()
    print(f"\n候选 {len(raw_pairs)} 条")

    ok, rejects = [], []
    for p in raw_pairs:
        good, why = accept(p, args.threshold)
        (ok if good else rejects).append((p, why))
    print(f"通过硬校验 {len(ok)} 条，剔除 {len(rejects)} 条")

    rows = dedupe([p for p, _ in ok])
    # 同一场会议最多 3 条，避免单场占比过高
    by_meet, picked = {}, []
    for p in rows:
        k = (p["meeting_url"])
        if by_meet.get(k, 0) >= 3:
            continue
        by_meet[k] = by_meet.get(k, 0) + 1
        picked.append(p)
        if len(picked) >= args.max:
            break

    if args.verify:
        print("\n[verify] 两侧 URL 实时请求 + 金标逐字命中复查 ...")
        rows = []
        for p in picked:
            s1, s2 = http_status(p["meeting_url"]), http_status(p["input_url"])
            hit = contiguous_hit(p["page_text"], p["gold_text"])
            rows.append({"meeting_url": p["meeting_url"], "input_url": p["input_url"],
                         "http_meeting": s1, "http_input": s2, "gold_hit": hit,
                         "date_gap_days": p["date_gap_days"], "match_score": p["match_score"]})
            if s1 != 200 or s2 != 200 or not hit:
                print(f"      [BAD] {s1}/{s2} hit={hit} {p['meeting_url']}")
        v = {
            "n": len(rows),
            "http200_both": sum(1 for r in rows if r["http_meeting"] == 200 and r["http_input"] == 200),
            "gold_hit": sum(1 for r in rows if r["gold_hit"]),
            "gap_le7": sum(1 for r in rows if r["date_gap_days"] is not None and abs(r["date_gap_days"]) <= 7),
            "rows": rows,
        }
        (CACHE / "verify-topup.json").write_text(json.dumps(v, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"      双 URL 200 {v['http200_both']}/{v['n']}；金标命中 {v['gold_hit']}/{v['n']}；"
              f"日期差≤7 {v['gap_le7']}/{v['n']}")

    out = CACHE / "pairs-topup.jsonl"
    with out.open("w", encoding="utf-8") as f:
        for p in picked:
            q = {k: v for k, v in p.items() if k != "page_text"}
            f.write(json.dumps(q, ensure_ascii=False) + "\n")

    stats = {
        "candidates": len(raw_pairs),
        "passed": len(ok),
        "rejected": len(rejects),
        "written": len(picked),
        "by_origin": {},
        "score": [p["match_score"] for p in picked],
        "gap": [p["date_gap_days"] for p in picked],
        "gold_chars": sorted(len(p["gold_text"]) for p in picked),
        "input_chars": sorted(len(p["input_text"]) for p in picked),
        "reject_reasons": {},
    }
    for p in picked:
        stats["by_origin"][p["origin"]] = stats["by_origin"].get(p["origin"], 0) + 1
    for p, why in rejects:
        key = re.sub(r"[\d.]+", "N", why)
        stats["reject_reasons"][key] = stats["reject_reasons"].get(key, 0) + 1
    (CACHE / "stats-topup.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))

    if args.append:
        target = DIR / "s3-eval-set-v2.jsonl"
        old = [json.loads(l) for l in target.read_text("utf-8").splitlines() if l.strip()]
        have = {(x["provenance"]["meeting_url"], x["provenance"]["input_url"]) for x in old}
        seq = max(x.get("seq", 0) for x in old)
        counter, added = {}, []
        for p in picked:
            if (p["meeting_url"], p["input_url"]) in have:
                continue
            counter[p["origin"]] = counter.get(p["origin"], 0) + 1
            rec = to_record(p, counter[p["origin"]])
            seq += 1
            rec["seq"] = seq
            added.append(rec)
        if added:
            with target.open("a", encoding="utf-8") as f:
                for rec in added:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"\n追加 {len(added)} 条 -> {target}（原 {len(old)} 条，现 {len(old) + len(added)} 条）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
