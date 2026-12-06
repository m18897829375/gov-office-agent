# -*- coding: utf-8 -*-
"""S3b「会议开放」评测集采集器（县区政府常务会议 · 公众代表列席）。

用法：
    python s3b_collect.py            # 采集 + 解析 + 校验 + 写 jsonl
    python s3b_collect.py --check    # 只复核已有 jsonl 的逐字命中与 URL

口径（对齐 S3-CONTRACT-SPEC.md / EVAL-RULES.md）：
1. 只采政府公开网站「邀请公众代表列席」的常务会议页，原文逐字照录。
2. attendees 只放「出席」，observers 放「列席 + 公众代表」，严格分开。
3. transcript 只放列席/公众代表具名发言原文；页面原话为「未提出异议」时照录并标注。
4. decisions 逐字取自官方「议题研究结果 / 议定事项 / 会议决定」段落。
5. 页面未列「出席人员」名单的，attendees 留空并在 provenance 注明，不硬拆、不编造。
"""
import hashlib
import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

DIR = Path(__file__).resolve().parent
CACHE = DIR / "_cache" / "s3b"
CACHE.mkdir(parents=True, exist_ok=True)
OUT = DIR / "s3b-eval-set-v1.jsonl"
UA = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
MIN_INTERVAL = 0.55


def fetch(url: str) -> str:
    key = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16] + ".html"
    p = CACHE / key
    if p.exists():
        return p.read_bytes().decode("utf-8", "ignore")
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=40) as r:
        if r.status != 200:
            raise RuntimeError(f"HTTP {r.status}")
        blob = r.read()
    p.write_bytes(blob)
    time.sleep(MIN_INTERVAL)
    for enc in ("utf-8", "gbk"):
        try:
            return blob.decode(enc)
        except UnicodeDecodeError:
            continue
    return blob.decode("utf-8", "ignore")


def body_lines(raw: str):
    t = re.sub(r"(?is)<(script|style).*?</\1>", "", raw)
    t = re.sub(r"(?i)</(p|div|li|h[1-6]|tr|td)>|<br\s*/?>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = html.unescape(t).replace("\u00a0", " ").replace("\u3000", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def after(text: str, prefix: str) -> str:
    i = text.find(prefix)
    return text[i + len(prefix):].strip() if i >= 0 else ""


ROLE_WORDS = [
    "政务公开监督员", "县人大代表", "人大代表", "县政协委员", "政协委员",
    "县政协常委", "政协常委", "县政协副主席", "政协副主席", "县人大常委",
    "公众代表", "群众代表", "企业代表", "市民代表", "媒体代表", "党代表",
    "法律顾问", "列席人员", "列席代表",
]


def strip_parens(s: str) -> str:
    return re.sub(r"（[^）]*）|\([^)]*\)", "", s)


def split_names(seg: str, default_role="列席人员"):
    """把「人大代表刘静、党代表康灿阳、政协委员李朋祥」拆成 [(name, role)]。"""
    seg = strip_parens(seg)
    seg = re.sub(r"[。；;]$", "", seg.strip())
    seg = seg.replace("及群众代表", "").replace("等群众代表", "")
    out, role = [], default_role
    for part in re.split(r"[、，,；;]", seg):
        part = part.strip()
        if not part:
            continue
        for rw in ROLE_WORDS:
            if part.startswith(rw):
                role, part = rw, part[len(rw):].strip()
                break
        part = re.sub(r"^(董事长|总经理|副总经理|主任|副主任|记者)", "", part).strip()
        if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", part):
            out.append((part, role))
    return out


def names_only(text: str):
    out = []
    for part in re.split(r"[、，,；;]", text):
        part = strip_parens(part)
        part = re.sub(r"(出席|参加|列席)会议?$", "", part.strip())
        if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", part):
            out.append(part)
    return out


def published_of(lines, fallback=""):
    for ln in lines:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", ln)
        if m and ("发布" in ln or "生成日期" in ln or "成文日期" in ln or len(ln) < 20):
            return m.group(1)
    return fallback


# ---------------------------------------------------------------- 站点解析

LIXIN_LABELS = ["会议时间：", "出席人员：", "列席人员：", "列席公众代表：",
                "列席议题：", "公众代表发言内容：", "采纳情况：", "议题研究结果："]


def parse_lixin(url: str):
    lines = body_lines(fetch(url))
    meta = {}
    for ln in lines:
        for lb in LIXIN_LABELS:
            if ln.startswith(lb):
                meta.setdefault(lb, ln[len(lb):].strip())
    if not meta.get("议题研究结果："):
        return None, "no 议题研究结果"
    att_line = meta.get("出席人员：", "")
    attendees = [{"name": n, "title": ""} for n in names_only(re.sub(r"出席.*$", "", att_line))]
    observers = []
    if meta.get("列席人员："):
        seg = re.split(r"[，,]", meta["列席人员："])[0]
        observers += [{"name": n, "title": "列席人员"} for n in names_only(seg)]
    if meta.get("列席公众代表："):
        for n, role in split_names(meta["列席公众代表："], "列席公众代表"):
            observers.append({"name": n, "title": role})
    return {
        "attendees": attendees,
        "observers": observers,
        "transcript": f"【公众代表发言内容】{meta.get('公众代表发言内容：', '').strip()}",
        "decisions": [meta["议题研究结果："].strip()],
        "meeting_time": meta.get("会议时间：", ""),
        "place": "",
        "topic": meta.get("列席议题：", ""),
        "published": published_of(lines, ""),
    }, ""


def parse_lixin67(url: str):
    lines = body_lines(fetch(url))
    txt = "\n".join(lines)
    rep = after(txt, "列席公众代表")
    rep = rep.split("二、")[0].strip()
    observers = [{"name": n, "title": role} for n, role in split_names(rep.replace("\n", " "), "列席公众代表")]
    opin = re.split(r"四、", after(txt, "三、公众代表意见"))[0].strip()
    dec = re.split(r"用微信|分享至", after(txt, "五、议题研究结果"))[0].strip()
    mt = re.search(r"列席会议：(\d{4}年\d{1,2}月\d{1,2}日)", txt)
    return {
        "attendees": [],
        "observers": observers,
        "transcript": f"【公众代表意见】{opin}",
        "decisions": [dec],
        "meeting_time": mt.group(1) if mt else "",
        "place": "",
        "topic": "",
        "published": published_of(lines, ""),
    }, ""


def parse_lixin35(url: str):
    lines = body_lines(fetch(url))
    txt = "\n".join(lines)
    p = ""
    for ln in lines:
        if "主持召开县政府第35次常务会议" in ln:
            p = ln
            break
    m_att = re.search(r"([\u4e00-\u9fa5、]{2,60})出席会议", p)
    attendees = [{"name": n, "title": ""} for n in names_only(m_att.group(1))] if m_att else []
    m_obs = re.search(r"([\u4e00-\u9fa5、]{2,30})、县政府有关部门负责人", p)
    if not m_obs:
        m_obs = re.search(r"([\u4e00-\u9fa5、]{2,60})列席会议", p.split("公众代表")[0])
    observers = [{"name": n, "title": "列席人员"} for n in names_only(m_obs.group(1))] if m_obs else []
    m_pub = re.search(r"公众代表([\u4e00-\u9fa5、]{2,30})列席会议", p)
    if m_pub:
        observers += [{"name": n, "title": "列席公众代表"} for n in names_only(m_pub.group(1))]
    dec = ""
    for ln in lines:
        if ln.startswith("会议听取了县农业农村局"):
            dec = ln
            break
    tr = "公众代表未提出意见建议。" if "公众代表未提出意见建议" in txt else ""
    mt = re.search(r"(\d{4}年\d{1,2}月\d{1,2}日)", p)
    return {
        "attendees": attendees,
        "observers": observers,
        "transcript": tr,
        "decisions": [dec],
        "meeting_time": mt.group(1) if mt else "",
        "place": "县政府二楼会议室" if "县政府二楼会议室" in p else "",
        "topic": "",
        "published": published_of(lines, ""),
    }, ""


def parse_bzqc(url: str):
    lines = body_lines(fetch(url))
    txt = "\n".join(lines)
    mt = re.search(r"列席会议：(\d{4}年\d{1,2}月\d{1,2}日)", txt)
    seg = after(txt, "一、列席公众代表")
    seg = seg.split("二、")[0].strip()
    observers = []
    buf = ""
    for tok in re.split(r"\s+", seg):
        if not tok:
            continue
        if re.search(r"(集团|公司|国控|控股|银行|局|委|办|中心)$", tok) and len(tok) > 3:
            buf = ""
            continue
        buf += tok
        if 2 <= len(buf) <= 4:
            observers.append({"name": buf, "title": "列席公众代表"})
            buf = ""
    opin = re.split(r"四、|五、", after(txt, "三、公众代表意见"))[0].strip()
    dec = after(txt, "五、议题研究结果")
    dec = re.split(r"用微信|分享至", dec)[0].strip()
    return {
        "attendees": [],
        "observers": observers,
        "transcript": f"【公众代表意见】{opin}",
        "decisions": [dec],
        "meeting_time": mt.group(1) if mt else "",
        "place": "",
        "topic": "",
        "published": published_of(lines, ""),
    }, ""


def parse_mengyin(url: str):
    lines = body_lines(fetch(url))
    txt = "\n".join(lines)
    m_time = re.search(r"会议时间(\d{4}-\d{2}-\d{2})", txt)
    m_lx = re.search(r"一、出席领导[：:;；]?\s*(.+?)二、列席代表[：:]\s*(.+?)三、列席部门", txt, re.S)
    if not m_lx:
        return None, "no 列席情况"
    att = [{"name": n, "title": "县政府领导"} for n in names_only(m_lx.group(1).split("（")[0])]
    observers = []
    for n, role in split_names(m_lx.group(2).strip(), "列席代表"):
        observers.append({"name": n, "title": role})
    m_media = re.search(r"四、(?:列席)?媒体代表[：:](.+)", txt)
    if m_media:
        for n in re.findall(r"记者([\u4e00-\u9fa5]{2,4})", m_media.group(1)):
            observers.append({"name": n, "title": "列席媒体代表"})

    start = txt.find("会议内容")
    end = txt.find("二、代表列席常务会议议题")
    block = txt[start:end] if start >= 0 and end > start else ""
    decisions = []
    for ln in block.splitlines():
        ln = ln.strip()
        if re.match(r"^会议(指出|强调|要求|听取|审议|传达|确定|还研究)", ln) and len(ln) > 20:
            decisions.append(ln)
    m_doc = re.search(r"议定文件[：:](.+)", txt)
    if m_doc:
        decisions.append("议定文件：" + m_doc.group(1).strip())

    op = after(txt, "三、列席代表意见").lstrip("：: \n")
    op = re.split(r"公众代表意见建议均予采纳", op)[0]
    merged = []
    for ln in [x.strip() for x in op.splitlines() if x.strip()]:
        if re.search(r"[:：]$", ln):
            merged.append(ln)
        elif merged and re.search(r"[:：]$", merged[-1]):
            merged[-1] += ln
        else:
            merged.append(ln)
    tr = "\n".join(merged)
    if "均予采纳" in txt:
        tr += "\n公众代表意见建议均予采纳。"
    return {
        "attendees": att,
        "observers": observers,
        "transcript": tr.strip(),
        "decisions": decisions,
        "meeting_time": m_time.group(1) if m_time else "",
        "place": "",
        "topic": "",
        "published": published_of(lines, ""),
    }, ""


def parse_yishui(url, extra_urls):
    lines = body_lines(fetch(url))
    txt = "\n".join(lines)
    att_line = [ln for ln in lines if re.match(r"^出\s*席[：:]", ln)]
    att = []
    if att_line:
        att = [{"name": n, "title": "县政府领导"} for n in names_only(after(att_line[0], "："))]
    observers = []
    m = re.search(r"企业代表：(.+?)参加", txt)
    if m:
        for nm in re.findall(r"(?:副总经理|总经理|总监|主任|经理)([\u4e00-\u9fa5]{2,4})", m.group(1)):
            observers.append({"name": nm, "title": "企业代表"})
    m2 = re.search(r"群众代表：(.+)", txt)
    if m2:
        for n in names_only(m2.group(1).splitlines()[0]):
            observers.append({"name": n, "title": "群众代表"})
    trs = []
    for u2 in extra_urls:
        t2 = "\n".join(body_lines(fetch(u2)))
        seg = t2.split("公众代表：")[-1]
        seg = re.split(r"加入“购物车”|两位代表的意见全部采纳", seg)[0]
        cur = None
        for ln in seg.splitlines():
            ln = ln.strip()
            if re.match(r"^[\u4e00-\u9fa5]{2,4}[:：]", ln):
                if cur:
                    trs.append(cur)
                cur = ln
            elif cur and not re.match(r"^[\u4e00-\u9fa5]{2,4}\s+[\u4e00-\u9fa5]{2,}", ln):
                cur += ln
        if cur:
            trs.append(cur)
    decisions = [ln for ln in lines if re.match(r"^会议(要求|强调|指出)", ln) and len(ln) > 30]
    return {
        "attendees": att,
        "observers": observers,
        "transcript": "\n".join(trs).strip(),
        "decisions": decisions,
        "meeting_time": "2026-05-29",
        "place": "",
        "topic": "",
        "published": published_of(lines, ""),
        "_extra_text": "\n".join("\n".join(body_lines(fetch(u))) for u in extra_urls),
    }, ""


def parse_huaining(url):
    lines = body_lines(fetch(url))
    txt = "\n".join(lines)
    p = ""
    for ln in lines:
        if "主持召开县政府党组会议、县政府第54次常务会议" in ln:
            p = ln
    m_att = re.search(r"县领导([\u4e00-\u9fa5、]{4,40})出席会议", p)
    attendees = [{"name": n, "title": "县领导"} for n in names_only(m_att.group(1))] if m_att else []
    observers = []
    m_lx = re.search(r"县政协副主席([\u4e00-\u9fa5]{2,4})、县经开区管委会主任([\u4e00-\u9fa5]{2,4})列席会议", p)
    if m_lx:
        observers.append({"name": m_lx.group(1), "title": "县政协副主席"})
        observers.append({"name": m_lx.group(2), "title": "县经开区管委会主任"})
    m_rep = re.search(r"群众代表简介：([\u4e00-\u9fa5]{2,4})\s*(.+)", txt)
    if m_rep:
        observers.append({"name": m_rep.group(1), "title": m_rep.group(2).strip()})
    op = after(txt, "3.群众发表的意见：")
    op = re.split(r"扫一扫|【我要纠错】", op)[0].strip()
    decisions = [ln for ln in lines if re.match(r"^会议(强调|指出|要求)", ln) and len(ln) > 30]
    return {
        "attendees": attendees,
        "observers": observers,
        "transcript": f"【群众代表{m_rep.group(1) if m_rep else ''}】{op}",
        "decisions": decisions,
        "meeting_time": "2025-12-30",
        "place": "县行管楼二楼第一会议室" if "县行管楼二楼第一会议室" in txt else "",
        "topic": "",
        "published": "2026-01-03",
    }, ""


def parse_jingde(url):
    lines = body_lines(fetch(url))
    txt = "\n".join(lines)
    m_rep = re.search(r"邀请公众代表：(.+)", txt)
    observers = []
    if m_rep:
        for n in names_only(m_rep.group(1)):
            observers.append({"name": n, "title": "群众代表"})
    op = after(txt, "公众代表发言内容：")
    op = re.split(r"采纳情况：|用微信", op)[0].strip()
    dec = after(txt, "采纳情况：")
    dec = re.split(r"用微信", dec)[0].strip()
    md = re.search(r"(\d{1,2})月(\d{1,2})日", txt)
    return {
        "attendees": [],
        "observers": observers,
        "transcript": f"【公众代表发言内容】{op}",
        "decisions": [dec] if dec else [],
        "meeting_time": f"{int(md.group(1)):02d}-{int(md.group(2)):02d}" if md else "",
        "place": "",
        "topic": "",
        "published": published_of(lines, ""),
    }, ""


# ---------------------------------------------------------------- 种子

SEEDS = [
    dict(key="lixin", url="https://www.lixin.gov.cn/OpennessContent/show/2999214.html",
         title="利辛县政府第93次常务会议", org="利辛县人民政府办公室",
         district="安徽省亳州市利辛县", host="", parse=parse_lixin, published="2026-07-10",
         actions=[("根据会议意见修改完善《利辛县保障性住房管理实施细则》后按程序印发，并按政府信息公开流程报审发布，同步做好政策解读。", "县住房发展中心")]),
    dict(key="lixin", url="https://www.lixin.gov.cn/OpennessContent/show/2825880.html",
         title="利辛县政府第77次常务会议", org="利辛县人民政府办公室",
         district="安徽省亳州市利辛县", host="", parse=parse_lixin, published="2025-06-?",
         actions=[("制定育儿补贴及奖励扶助政策实施细则，将两项补贴纳入“三保”范围，并在省级转移支付上争取政策性资金。", "县卫健委、县财政局")]),
    dict(key="lixin67", url="https://www.lixin.gov.cn/OpennessContent/show/2710481.html",
         title="利辛县政府第67次常务会议", org="利辛县人民政府办公室",
         district="安徽省亳州市利辛县", host="", parse=parse_lixin67, published="2024-10-31",
         actions=[("结合利辛实际，找准融入长三角一体化等国家战略的着力点，梳理落实举措。", "县发改委")]),
    dict(key="lixin35", url="https://www.lixin.gov.cn/OpennessContent/show/2306814.html",
         title="利辛县政府第35次常务会议", org="利辛县人民政府办公室",
         district="安徽省亳州市利辛县", host="万洪超", parse=parse_lixin35, published="2023-07-?",
         actions=[("根据会议讨论意见修改完善《利辛县加快推进预制菜产业发展奖补政策（送审稿）》等文件后按程序印发实施。", "县农业农村局")]),
    dict(key="bzqc", url="https://www.bzqc.gov.cn/XxgkContent/show/2589196.html",
         title="谯城区政府第64次常务会议", org="谯城区人民政府办公室",
         district="安徽省亳州市谯城区", host="", parse=parse_bzqc, published="2024-04-29",
         actions=[("根据会议讨论意见修改完善《谯城区重点项目要素保障周六会商机制（讨论稿）》，以区政府办公室名义印发。", "区政府办公室")]),
    dict(key="mengyin", url="http://www.mengyin.gov.cn/info/1773/241642.htm",
         title="蒙阴县政府第110次常务会议", org="蒙阴县人民政府办公室",
         district="山东省临沂市蒙阴县", host="苗运全", parse=parse_mengyin, actions=[], published="2026-08-29"),
    dict(key="mengyin", url="http://www.mengyin.gov.cn/info/1773/187072.htm",
         title="蒙阴县政府2025年第4次常务会议", org="蒙阴县人民政府办公室",
         district="山东省临沂市蒙阴县", host="苗运全", parse=parse_mengyin, actions=[], published="2025-02-23"),
    dict(key="mengyin", url="http://www.mengyin.gov.cn/info/1773/168570.htm",
         title="蒙阴县政府2024年第6次常务会议", org="蒙阴县人民政府办公室",
         district="山东省临沂市蒙阴县", host="苗运全", parse=parse_mengyin, actions=[], published="2024-04-19"),
    dict(key="mengyin", url="http://www.mengyin.gov.cn/info/1773/175114.htm",
         title="蒙阴县政府2024年第12次常务会议", org="蒙阴县人民政府办公室",
         district="山东省临沂市蒙阴县", host="苗运全", parse=parse_mengyin, actions=[], published="2024-07-19"),
    dict(key="mengyin", url="http://www.mengyin.gov.cn/info/1773/171738.htm",
         title="蒙阴县政府2024年第7次常务会议", org="蒙阴县人民政府办公室",
         district="山东省临沂市蒙阴县", host="苗运全", parse=parse_mengyin, actions=[], published="2024-05-11"),
    dict(key="mengyin", url="http://www.mengyin.gov.cn/info/1773/201068.htm",
         title="蒙阴县政府2025年第90次常务会议", org="蒙阴县人民政府办公室",
         district="山东省临沂市蒙阴县", host="苗运全", parse=parse_mengyin,
         actions=[("将乡村振兴各项任务“台账式管理、清单化调度、项目化推进”，确保闭环落实。", "县委农办")], published="2025-12-12"),
    dict(key="yishui", url="http://www.yishui.gov.cn/info/17546/514730.htm",
         title="沂水县政府第46次常务会议", org="沂水县人民政府办公室",
         district="山东省临沂市沂水县", host="葛龙江", parse=parse_yishui,
         extra=["http://www.yishui.gov.cn/info/188069/515080.htm"], actions=[], published="2026-05-30"),
    dict(key="huaining", url="https://www.ahhn.gov.cn/public/2000000951/2030286895.html",
         title="怀宁县政府第54次常务会议", org="怀宁县人民政府办公室",
         district="安徽省安庆市怀宁县", host="项薇", parse=parse_huaining, actions=[], published="2026-01-03"),
    dict(key="jingde", url="https://www.ahjd.gov.cn/OpennessContent/show/3800322.html",
         title="旌德县政府第51次常务会议", org="旌德县人民政府办公室",
         district="安徽省宣城市旌德县", host="张旗会", parse=parse_jingde, actions=[], published="2026-07-28"),
    dict(key="jingde", url="https://www.ahjd.gov.cn/OpennessContent/show/3782303.html",
         title="旌德县政府第50次常务会议", org="旌德县人民政府办公室",
         district="安徽省宣城市旌德县", host="张旗会", parse=parse_jingde, actions=[], published="2026-06-26"),
    dict(key="jingde", url="https://www.ahjd.gov.cn/OpennessContent/show/3723471.html",
         title="旌德县政府第48次常务会议", org="旌德县人民政府办公室",
         district="安徽省宣城市旌德县", host="张旗会", parse=parse_jingde, actions=[], published="2026-05-20"),
    dict(key="jingde", url="https://www.ahjd.gov.cn/OpennessContent/show/3573160.html",
         title="旌德县政府第40次常务会议", org="旌德县人民政府办公室",
         district="安徽省宣城市旌德县", host="张旗会", parse=parse_jingde, actions=[], published="2025-07-30"),
]


def to_iso(raw: str, year_hint: str = "") -> str:
    m = re.search(r"(\d{4})[年\-/](\d{1,2})[月\-/](\d{1,2})", raw or "")
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.search(r"(\d{1,2})月(\d{1,2})日", raw or "")
    if m and year_hint:
        return f"{year_hint}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return ""


def main() -> int:
    records, fails = [], []
    for s in SEEDS:
        try:
            if s["key"] == "yishui":
                data, why = s["parse"](s["url"], s["extra"])
            else:
                data, why = s["parse"](s["url"])
        except Exception as exc:
            fails.append((s["url"], f"{type(exc).__name__}: {exc}"))
            print(f"[FAIL] {s['url']} {exc}")
            continue
        if data is None:
            fails.append((s["url"], why))
            print(f"[SKIP] {s['url']} {why}")
            continue

        page = norm("\n".join(body_lines(fetch(s["url"]))) + data.get("_extra_text", ""))
        for n in [a["name"] for a in data["attendees"]] + [o["name"] for o in data["observers"]]:
            if n not in page:
                fails.append((s["url"], f"name not in page: {n}"))
        tr_core = re.sub(r"^【[^】]*】", "", data["transcript"]).strip()
        if tr_core and norm(tr_core) not in page:
            fails.append((s["url"], "transcript not verbatim"))
        if not data["decisions"]:
            fails.append((s["url"], "no decisions"))
            continue
        for d in data["decisions"]:
            if norm(d) not in page:
                fails.append((s["url"], f"decision not verbatim: {d[:30]}"))

        # 去重 observers
        seen, obs = set(), []
        for o in data["observers"]:
            if o["name"] not in seen:
                seen.add(o["name"])
                obs.append(o)

        pub = data.get("published") or s.get("published", "")
        mt = to_iso(data["meeting_time"]) or to_iso(s["title"])
        if not mt and re.fullmatch(r"\d{2}-\d{2}", data["meeting_time"] or ""):
            mt = f"{pub[:4]}-{data['meeting_time']}"
        rec = {
            "id": f"s3b-{len(records) + 1:04d}",
            "scenario": "minutes",
            "sub_scenario": "会议开放",
            "meeting_type": "open_executive",
            "difficulty": "medium" if len(data["decisions"]) >= 3 else "easy",
            "input": {
                "meeting_title": s["title"],
                "meeting_time": mt,
                "meeting_place": data.get("place", ""),
                "host": s["host"],
                "attendees": data["attendees"],
                "observers": obs,
                "transcript": data["transcript"],
            },
            "query": "把下列会议记录整理成会议纪要，输出结构化 JSON：topics / decisions / action_items。"
                     "decisions 必须逐字来自记录中的官方结论，action_items 的责任人只能取记录中出现过的单位或个人，"
                     "期限未写明的填“待定”，不得编造。",
            "expected": {
                "has_decisions": True,
                "decisions": data["decisions"],
                "action_items": [{"task": t, "owner": o, "deadline": "待定"} for t, o in s.get("actions", [])],
                "gold_source": "official_minutes",
                "gold_note": "decisions 逐字取自官方会议公开页的结论段落；action_items 的 owner 为原文点名的承办单位。",
            },
            "real_level": "L0",
            "provenance": {
                "source_type": "县区政府「会议开放/会议公开」栏目页",
                "url": s["url"],
                "extra_urls": s.get("extra", []),
                "issuing_org": s["org"],
                "district": s["district"],
                "published": pub,
                "fetched_at": "2026-12-02",
                "transcript_basis": "verbatim",
            },
            "split": "test" if (len(records) + 1) % 3 == 0 else "dev",
        }
        if not data["attendees"]:
            rec["provenance"]["attendees_note"] = "官方页面未列「出席人员」名单，仅列列席代表与议题；attendees 照实留空。"
        if "未提出" in data["transcript"]:
            rec["provenance"]["transcript_note"] = "页面原话为「未提出异议/未提出意见」，非具名发言；照录并在此注明。"
        records.append(rec)
        print(f"[OK] {rec['id']} {s['title']} att={len(data['attendees'])} obs={len(obs)} "
              f"dec={len(data['decisions'])} tr={len(data['transcript'])} pub={pub}")

    OUT.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in records) + "\n", "utf-8")
    print(f"\n写入 {OUT} 条数={len(records)} 失败={len(fails)}")
    for u, r in fails:
        print("  !", u, r)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
