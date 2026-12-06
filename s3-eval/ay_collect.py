# -*- coding: utf-8 -*-
"""岱岳区「议题解读（汇报材料）→ 常务会议议定事项」成对采集。

用法：python ay_collect.py [--max-meetings N]
产物：pairs.jsonl / stats.json / _cache/ay/*.html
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

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "ay"
BASE = "http://www.daiyue.gov.cn"
COL_MEET = BASE + "/col/col267174/index.html?number=TAB51010501"
COL_INTERP = BASE + "/col/col280304/index.html?number=TAB51010503"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0)"}

CACHE.mkdir(parents=True, exist_ok=True)


def get(url: str, refresh: bool = False) -> str:
    key = hashlib.sha1(url.encode()).hexdigest()[:16] + ".html"
    p = CACHE / key
    if p.exists() and not refresh:
        return p.read_text("utf-8", errors="ignore")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read().decode("utf-8", "ignore")
    p.write_text(raw, encoding="utf-8")
    time.sleep(0.4)
    return raw


def body_text(raw: str) -> str:
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ")
    lines = [ln.strip() for ln in t.splitlines() if ln.strip()]
    return "\n".join(ln for ln in lines if len(ln) > 15)


# ---------- 列表 ----------

def meeting_index() -> list[dict]:
    """常务会议公开：数据以 XML 内嵌在首页，翻页走 dataproxy。"""
    out, page = [], 1
    while page <= 20:
        if page == 1:
            raw = get(COL_MEET)
        else:
            url = (BASE + "/module/web/jpage/dataproxy.jsp?page=" + str(page)
                   + "&webid=306&path=http://www.daiyue.gov.cn/&columnid=267174"
                   "&unitid=582350&webname=%25E5%25B2%25B1%25E5%25B2%25B3%25E5%258C%25BA"
                   "%25E4%25BA%25BA%25E6%25B0%2591%25E6%2594%25BF%25E5%25BA%259C&permissiontype=0")
            try:
                raw = get(url)
            except Exception:
                break
        recs = re.findall(
            r'<span class="date">(\d{4}-\d{2}-\d{2})</span>\s*<a href="([^"]+art_267174_(\d+)\.html[^"]*)"[^>]*>([^<]+)</a>',
            raw,
        )
        if not recs:
            break
        new = 0
        for date, href, aid, title in recs:
            if any(o["id"] == aid for o in out):
                continue
            # href 带中文查询串（?ymd=2026年08月17日），urllib 无法编码，直接去掉
            clean = href.split("?")[0]
            out.append({"date": date, "url": clean, "id": aid, "title": title.strip()})
            new += 1
        if new == 0:
            break
        page += 1
    return out


def interp_index() -> list[dict]:
    """议题解读：静态 art 链接，翻页试 index_N。"""
    out, page = [], 1
    while page <= 10:
        url = COL_INTERP if page == 1 else COL_INTERP.replace("/index.html", f"/index_{page}.html")
        try:
            raw = get(url)
        except Exception:
            break
        arts = re.findall(r'href="([^"]*art_280304_(\d+)\.html[^"]*)"[^>]*>(.*?)</a>', raw, re.S)
        new = 0
        for href, aid, title in arts:
            t = html.unescape(re.sub(r"<[^>]+>", "", title)).strip()
            if not t or any(o["id"] == aid for o in out):
                continue
            out.append({"url": href if href.startswith("http") else BASE + href,
                        "id": aid, "title": t})
            new += 1
        if new == 0:
            break
        page += 1
    return out


# ---------- 详情 ----------

TOPIC_RE = re.compile(r"^([一二三四五六七八九十]{1,3})、\s*(.+)$")


def parse_meeting(raw: str) -> dict:
    txt = body_text(raw)
    lines = txt.splitlines()
    m = re.search(r"(\d{4})年第([一二三四五六七八九十百]+)次", txt)
    title = ""
    for ln in lines[:6]:
        if "常务会议" in ln and len(ln) < 40:
            title = ln
            break
    d = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", txt)

    topics, cur = [], None
    for ln in lines:
        mm = TOPIC_RE.match(ln)
        if mm and ("研究" in ln or "听取" in ln or "传达" in ln or "审议" in ln or len(ln) > 8):
            if cur:
                topics.append(cur)
            cur = {"no": mm.group(1), "title": mm.group(2).strip(), "lines": []}
        elif cur is not None:
            cur["lines"].append(ln)
    if cur:
        topics.append(cur)
    for t in topics:
        t["text"] = "\n".join(t.pop("lines")).strip()

    # 页面会把正文渲染两遍（桌面版 + 移动版），按（序号, 标题前 30 字）去重
    seen, uniq = set(), []
    for t in topics:
        key = (t["no"], t["title"][:30])
        if key in seen:
            continue
        seen.add(key)
        uniq.append(t)
    topics = uniq

    return {
        "meeting_title": title,
        "meeting_no": m.group(0) if m else "",
        "meeting_date": f"{d.group(1)}-{int(d.group(2)):02d}-{int(d.group(3)):02d}" if d else "",
        "topics": [t for t in topics if len(t["text"]) > 30],
        "raw_len": len(txt),
    }


ORG_RE = re.compile(r"(区[\u4e00-\u9fa5]{1,12}(?:局|委|办|中心|大队|院|部))")


def parse_interp(raw: str) -> dict:
    txt = body_text(raw)
    lines = txt.splitlines()
    title = next((ln for ln in lines if ln.endswith("的议题解读")), "")
    # 汇报正文标题：第一行以「关于」开头且含「的汇报/情况/说明」
    doc_title = ""
    for ln in lines:
        if ln.startswith("关于") and re.search(r"(汇报|情况|说明|意见|方案|提纲|目录|稿)", ln) and len(ln) < 60:
            doc_title = ln
            break
    orgs = ORG_RE.findall(txt[:600])
    dm = re.search(r"(\d{4}-\d{2}-\d{2})\s+\d{2}:\d{2}", txt)
    return {
        "page_title": title,
        "doc_title": doc_title,
        "org": orgs[0] if orgs else "",
        "pub_date": dm.group(1) if dm else "",
        "text": txt,
    }


# ---------- 匹配 ----------

def norm(s: str) -> str:
    s = re.sub(r"^(研究|关于|听取|传达|审议|学习)+", "", s)
    s = re.sub(r"(的议题解读|的汇报|有关情况|情况|的起草情况|起草情况|的说明)+$", "", s)
    s = re.sub(r"[《》「」（）()\s、，。：:；;“”\"']", "", s)
    return s


def score(a: str, b: str) -> float:
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return 0.0
    return SequenceMatcher(None, na, nb).ratio()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-meetings", type=int, default=0)
    ap.add_argument("--threshold", type=float, default=0.55)
    args = ap.parse_args()

    print("[1/4] 拉会议列表 ...")
    meetings = meeting_index()
    if args.max_meetings:
        meetings = meetings[: args.max_meetings]
    print(f"      会议 {len(meetings)} 场：{meetings[0]['date'] if meetings else '-'} → {meetings[-1]['date'] if meetings else '-'}")

    print("[2/4] 拉议题解读列表 ...")
    interps = interp_index()
    print(f"      解读页 {len(interps)} 个")

    print("[3/4] 抓详情 ...")
    mdata = []
    for i, m in enumerate(meetings, 1):
        try:
            d = parse_meeting(get(m["url"]))
        except Exception as exc:  # noqa: BLE001
            print(f"      [ERR] {m['url']} {exc!r}")
            continue
        d.update(url=m["url"], list_title=m["title"], list_date=m["date"])
        mdata.append(d)
    print(f"      会议页 {len(mdata)}，议题合计 {sum(len(d['topics']) for d in mdata)}")

    idata = []
    for it in interps:
        try:
            d = parse_interp(get(it["url"]))
        except Exception as exc:  # noqa: BLE001
            print(f"      [ERR] {it['url']} {exc!r}")
            continue
        d.update(url=it["url"], list_title=it["title"])
        idata.append(d)
    print(f"      解读页 {len(idata)}")

    print("[4/4] 议题对齐 ...")
    # 全局贪心一对一：先算所有 (议题, 解读页) 分数，按分降序分配，两侧各只用一次
    cand = []
    for mi, d in enumerate(mdata):
        for ti, t in enumerate(d["topics"]):
            for ji, it in enumerate(idata):
                s = max(score(t["title"], it["list_title"]), score(t["title"], it["doc_title"]))
                if s >= args.threshold:
                    cand.append((s, mi, ti, ji))
    cand.sort(reverse=True)

    used_t, used_i, chosen = set(), set(), []
    for s, mi, ti, ji in cand:
        if (mi, ti) in used_t or ji in used_i:
            continue
        used_t.add((mi, ti))
        used_i.add(ji)
        chosen.append((s, mi, ti, ji))
    chosen.sort(key=lambda x: (mdata[x[1]]["meeting_date"], x[2]), reverse=True)

    ORG_IN_TOPIC = re.compile(r"听取\s*(区[\u4e00-\u9fa5]{1,10}?(?:局|委|办|中心|大队|院|部))")
    pairs = []
    for s, mi, ti, ji in chosen:
        d, t, it = mdata[mi], mdata[mi]["topics"][ti], idata[ji]
        om = ORG_IN_TOPIC.search(t["title"])
        gap = None
        if d["meeting_date"] and it.get("pub_date"):
            try:
                gap = (time.mktime(time.strptime(it["pub_date"], "%Y-%m-%d"))
                       - time.mktime(time.strptime(d["meeting_date"], "%Y-%m-%d"))) / 86400
                gap = int(gap)
            except Exception:  # noqa: BLE001
                gap = None
        pairs.append({
            "pair_id": f"ay-{d['meeting_no'] or d['meeting_date']}-{ti+1}",
            "district": "山东省泰安市岱岳区",
            "meeting_no": d["meeting_no"],
            "meeting_date": d["meeting_date"],
            "input_date": it.get("pub_date", ""),
            "date_gap_days": gap,
            "topic_title": t["title"],
            "input_title": it["doc_title"] or it["list_title"],
            "input_org": om.group(1) if om else "",
            "input_text": it["text"],
            "gold_text": t["text"],
            "match_score": round(s, 3),
            "meeting_url": d["url"],
            "input_url": it["url"],
            "source": "real_public",
        })

    stats = {
        "meetings": len(mdata),
        "topics": sum(len(d["topics"]) for d in mdata),
        "interp_pages": len(idata),
        "pairs": len(pairs),
        "topic_coverage": round(len(pairs) / max(1, sum(len(d["topics"]) for d in mdata)), 3),
        "interp_used": len(used_i),
        "interp_unused": len(idata) - len(used_i),
        "score_min": min((p["match_score"] for p in pairs), default=0),
        "score_mean": round(sum(p["match_score"] for p in pairs) / max(1, len(pairs)), 3),
        "meeting_date_range": [mdata[0]["meeting_date"], mdata[-1]["meeting_date"]] if mdata else [],
    }

    with (DIR / "pairs.jsonl").open("w", encoding="utf-8") as f:
        for p in pairs:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    (DIR / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n===== 统计 =====")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    print(f"\n写入 {DIR / 'pairs.jsonl'}")
    for p in pairs[:5]:
        print(f"\n--- {p['pair_id']}  score={p['match_score']}  {p['meeting_date']}")
        print("  议题:", p["topic_title"])
        print("  输入:", p["input_title"], "| 单位:", p["input_org"])
        print("  输入字数:", len(p["input_text"]), " 金标字数:", len(p["gold_text"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
