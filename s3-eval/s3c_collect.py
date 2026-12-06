# -*- coding: utf-8 -*-
"""S3c 采集器：人大常委会会议纪要/公报 → S3 合同评测集（子集 s3c）。

目标 20 条（lead 2026-12-02 修订，原 40）。
只收政府/人大公开网站；HTML 优先，PDF 需可文本抽取。
缓存 _cache/s3c/ ；同站间隔 >= 0.5s。

用法：
    python s3c_collect.py            # 抓取+构建+自检，写 s3c-eval-set-v1.jsonl
    python s3c_collect.py --check    # 只对已有 jsonl 做逐字/URL 复核
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter

import requests
import urllib3

urllib3.disable_warnings()

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, "_cache", "s3c")
OUT = os.path.join(ROOT, "s3c-eval-set-v1.jsonl")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
HDR = {"User-Agent": UA}
MIN_GAP = 0.6          # 单站间隔 ≥0.5s
FETCHED_AT = dt.date.today().isoformat()

# ---------------------------------------------------------------- fetch/cache


def _cache_path(url: str, ext: str) -> str:
    key = hashlib.md5(url.encode()).hexdigest()[:16]
    tail = re.sub(r"[^A-Za-z0-9]+", "_", url.split("//", 1)[-1])[-60:]
    return os.path.join(CACHE, f"{tail}_{key}{ext}")


def fetch(url: str, ext: str, force: bool = False) -> tuple[int, bytes]:
    """带缓存抓取；HTTPS 证书链异常的站点回退到 curl。"""
    os.makedirs(CACHE, exist_ok=True)
    p = _cache_path(url, ext)
    if os.path.exists(p) and not force:
        return 200, open(p, "rb").read()
    status, blob = 0, b""
    try:
        r = requests.get(url, timeout=90, headers=HDR, verify=False)
        status, blob = r.status_code, r.content
    except Exception:
        status, blob = 0, b""
    if status != 200:
        tmp = p + ".curl"
        cp = subprocess.run(
            ["curl.exe", "-sS", "-L", "--max-time", "120", "-A", UA,
             "-o", tmp, "-w", "%{http_code}", url],
            capture_output=True, text=True)
        code = (cp.stdout or "").strip()
        if code == "200" and os.path.exists(tmp):
            blob = open(tmp, "rb").read()
            status = 200
        if os.path.exists(tmp):
            os.remove(tmp)
    if status == 200 and blob:
        open(p, "wb").write(blob)
    time.sleep(MIN_GAP)
    return status, blob


# ---------------------------------------------------------------- text utils

TAG_DROP = re.compile(r"(?is)<(script|style|noscript|iframe).*?</\1>")
TAG_BR = re.compile(r"(?is)<br\s*/?>")
TAG_END = re.compile(r"(?is)</(p|div|tr|h[1-6]|li|td|span|section|article)>")
TAG_ANY = re.compile(r"(?s)<[^>]+>")
ENT = (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'))


def html_lines(blob: bytes) -> list[str]:
    raw = blob.decode("utf-8", "ignore")
    if raw.count("\ufffd") > 20:            # 解码失败则按 GBK 再试
        raw = blob.decode("gbk", "ignore")
    t = TAG_DROP.sub("", raw)
    t = TAG_BR.sub("\n", t)
    t = TAG_END.sub("\n", t)
    t = TAG_ANY.sub("", t)
    for a, b in ENT:
        t = t.replace(a, b)
    t = t.replace("\u3000", " ").replace("\xa0", " ")
    return [ln.strip() for ln in t.splitlines() if ln.strip()]


def pdf_text(blob: bytes) -> str:
    from pypdf import PdfReader
    import io as _io
    rd = PdfReader(_io.BytesIO(blob))
    return "\n".join((pg.extract_text() or "") for pg in rd.pages)


def pdf_flat(blob: bytes) -> str:
    """PDF 版式还原：按行直拼（中文 PDF 的换行多为版式折行），
    保留行内空格（姓名如「王 森」靠行内空格分隔），压缩多余空格，
    并修掉数字与量词之间的排版空格。"""
    t = pdf_text(blob)
    t = t.replace("\u3000", " ")
    t = "".join(ln.strip() for ln in t.splitlines())
    t = re.sub(r" {2,}", " ", t)
    t = re.sub(r"(?<=\d) (?=[年月日人时点分届次号%])", "", t)
    t = re.sub(r"(?<=[年月日人]) (?=\d)", "", t)
    return t.strip()


PAGE_MARK = re.compile(r"(?<![\d])(?:[—–]{1,2}|-)\s*\d{1,3}\s*(?:[—–]{1,2}|-)(?![\d])")


def strip_page_marks(t: str) -> str:
    """去掉 PDF 页码标记（— 12 —）。页码属版式噪声，非正文内容；
    采集与校验两侧统一剔除，见报告「已知处理」。"""
    return PAGE_MARK.sub("", t or "")


def nw(s: str) -> str:
    """去全部空白（校验口径）。"""
    return re.sub(r"\s+", "", s or "")


def one_line(s: str) -> str:
    """压缩为单行（PDF 解析用）。"""
    return re.sub(r"\s+", " ", s or "").strip()


def slice_between(text: str, start_pat: str, end_pat: str, after: int = 0) -> str:
    m = re.search(start_pat, text[after:])
    if not m:
        return ""
    s = after + m.start()
    m2 = re.search(end_pat, text[s:])
    e = s + (m2.start() if m2 else len(text) - s)
    return text[s:e]


def cn_date(y, m, d) -> str:
    return "%04d-%02d-%02d" % (int(y), int(m), int(d))


def sentences(t: str) -> list[str]:
    out = []
    for seg in re.split(r"(?<=。)", t):
        seg = seg.strip()
        if seg:
            out.append(seg)
    return out


# ---------------------------------------------------------------- adapters
# 每个 adapter 返回：title / date / place / attendees[(name,title)] /
# observers[(name,title)] / transcript / decisions[..] / action_items[..] /
# published / count_note / basis

LEADER_ROLES = ("主任", "副主任", "秘书长", "副秘书长")


def parse_role_list(seg: str) -> list[dict]:
    """「主任张春龙，副主任卫建平、贺申发，委员乔建军、…」→ [{name,title}]"""
    out, role = [], ""
    seg = re.sub(r"^[\u4e00-\u9fa5]{0,8}?人大常委会", "", seg.strip())
    for part in re.split(r"[，,]", seg):
        part = part.strip("。 ；;")
        if not part:
            continue
        m = re.match(r"^(常委会)?(主任|副主任|秘书长|委员|党组成员)(.*)$", part)
        if m:
            role = m.group(2)
            part = m.group(3)
        for nm in re.split(r"[、]", part):
            nm = nm.strip("。 ；;")
            nm = re.sub(r"（女）|\(女\)|（男）", "", nm)
            nm = re.sub(r"^(和|及|以及)", "", nm)
            if 2 <= len(nm) <= 4 and re.fullmatch(r"[\u4e00-\u9fa5·]+", nm):
                out.append({"name": nm, "title": role})
    return out


NAME_AFTER_ROLE = re.compile(
    r"(?:市政府|区政府|县政府|市|区|县)?(?:人大)?(?:常委会)?"
    r"(副主任|主任|秘书长|副秘书长|副市长|副区长|副县长|检察长|副检察长|"
    r"院长|副院长|监委主任|局长|副局长)([\u4e00-\u9fa5]{2,3})")


def persons_from(text: str) -> list[dict]:
    out, seen = [], set()
    for role, nm in NAME_AFTER_ROLE.findall(text):
        if nm in seen:
            continue
        seen.add(nm)
        out.append({"name": nm, "title": role})
    return out


UNIT = re.compile(
    r"(?:市|区|县|省)?[\u4e00-\u9fa5]{2,14}?"
    r"(?:人民法院|人民检察院|人民政府|监察委员会|人大常委会|办公室|发改委|发改委|"
    r"财政局|审计局|教育局|人社局|卫健委|文旅局|住建局|交通局|农业农村局|"
    r"规划和自然资源局|生态环境局|司法局|公安局|应急管理局|市场监督管理局|"
    r"统计局|民政局|商务局|科技局|工信局|大数据局|医保局|税务局|城管局|"
    r"国资委|金融局|体育局|退役军人事务局|信访局|档案局|机关事务局|"
    r"中级人民法院|铁路运输法院|公司|医院|学校|中心)")


def units_from(text: str) -> list[dict]:
    out, seen = [], set()
    for u in UNIT.findall(text):
        u = u.strip("、，。；")
        if len(u) < 4 or u in seen:
            continue
        seen.add(u)
        out.append({"name": u, "title": "列席单位"})
    return out


def decision_sents(body: str) -> list[str]:
    keys = ("表决通过", "表决方式通过", "审议表决", "举手表决", "决定批准",
            "会议同意", "原则通过", "投票表决", "电子表决")
    dec = [s for s in sentences(body) if any(k in s for k in keys)]
    # 去掉「表决通过监票员名单」这类程序性短句之外的一律保留；逐字不改
    return dec


ACTION_KEYS = ("会议要求", "责成", "交由", "牵头", "承办", "下一步", "限期")
PROC_PAT = re.compile(
    r"报[\u4e00-\u9fa5]{0,14}(?:人民代表大会|人大常委会)?备案"
    r"|同意提交[\u4e00-\u9fa5]{0,14}审议"
    r"|要求(?:区|县|市)(?:人民政府|政府)")
OWNER_PAT = re.compile(
    r"((?:区|县|市)(?:人民政府|政府)|(?:区|县|市)人大常委会"
    r"|(?:区|县|市)(?:人民法院|人民检察院|法院|检察院)"
    r"|(?:区|县|市)[\u4e00-\u9fa5]{2,8}?(?:局|委|办|中心)"
    r"|各街道办事处)")


def action_items_from(units: list[str]) -> list[dict]:
    """承办事项/后续程序：优先取「会议要求…」类定责句，其次取「报…备案 /
    提请…审议」类后续程序；owner 必须能在原文点名，否则不产出（不得写「待定」）。"""
    out = []
    for s in units:
        if s.startswith("列席") or "列席会议的有" in s or "出席了会议" in s:
            continue
        mo = OWNER_PAT.search(s)
        is_act = any(k in s for k in ACTION_KEYS)
        is_proc = bool(PROC_PAT.search(s)) and ("表决" not in s or "备案" in s)
        if not (is_act or is_proc):
            continue
        owner = mo.group(1) if mo else ""
        if not owner and "人大常委会" in s:
            owner = "人大常委会"
        if not owner:
            continue
        out.append({"item": s, "owner": owner, "deadline": "待定"})
    return out


# ---- 福田（HTML，深圳）----------------------------------------------------
def ad_ft(blob: bytes) -> dict:
    lines = html_lines(blob)
    title = ""
    for ln in lines[:6]:
        if "会议纪要" in ln and " - " in ln:
            title = ln.split(" - ")[0].strip()
            break
    start = next((i for i, ln in enumerate(lines)
                  if re.match(r"^\d{4}年\d{1,2}月\d{1,2}日，", ln)), None)
    if start is None:
        return {}
    end = next((i for i in range(start, len(lines)) if lines[i].startswith("相关附件")),
               len(lines))
    body_lines = lines[start:end]
    body = "\n".join(body_lines)
    flat = nw(body)
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", body)
    date = cn_date(*m.groups())
    cm = re.search(r"会议应出席(\d+)人，实出席(\d+)人(?:，请假(\d+)人)?", flat)
    note = cm.group(0) if cm else ""
    att = persons_from(body)
    # 纪要正文里的人大常委会主任=出席；其余 主任/局长 多为报告人，剔除
    att = [a for a in att if a["title"] in LEADER_ROLES and "人大常委会" in body[
        max(0, body.find(a["name"]) - 12):body.find(a["name"]) + len(a["name"])]]
    dec = []
    for it in re.split(r"(?m)^(?=[一二三四五六七八九十]+、)", body):
        it = it.strip()
        if it and any(k in it for k in ("表决", "通过", "同意")):
            dec.append(it)
    acts = [x.strip() for x in re.split(r"(?m)^(?=[一二三四五六七八九十]+、)", body)
            if "会议要求" in x]
    return {
        "title": title,
        "date": date,
        "place": (re.search(r"在([\u4e00-\u9fa5]{4,20}?)主持召开", flat) or [None, ""])[1],
        "attendees": att,
        "observers": [],
        "transcript": body,
        "decisions": dec,
        "action_items": action_items_from(acts),
        "count_note": note,
        "published": (re.search(r"发布时间：(\d{4}-\d{2}-\d{2})", "\n".join(lines)) or [None, ""])[1],
    }


# ---- 乡宁（HTML，山西）----------------------------------------------------
def ad_xn(blob: bytes) -> dict:
    lines = html_lines(blob)
    title = ""
    for ln in lines[:3]:
        if "会议纪要" in ln:
            title = ln.split("-")[0].strip().lstrip("\ufeff").strip()
            break
    start = next((i for i, ln in enumerate(lines) if ln.startswith("当前位置")), 0) + 1
    for i in range(start, len(lines)):
        if lines[i].lstrip("\ufeff") == title:
            start = i + 1
            break
    end = next((i for i in range(start, len(lines))
                if lines[i].startswith(("上一条", "【关闭】", "返回首页"))), len(lines))
    body = "\n".join(lines[start:end])          # 整段保留，保证与页面连续
    flat = nw(body)
    dm = re.search(r"于(\d{4})年(\d{1,2})月(\d{1,2})日", flat) or \
        re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", flat)
    date = cn_date(*dm.groups()) if dm else ""
    # 正文首行的「发布时间 / 点击」属页面元数据，切掉（切头不影响连续性）
    body = re.sub(r"^\s*\d{4}年\d{2}月\d{2}日\s+\d{1,2}:\d{2}.*?点击：\[\d*\]\s*", "", body)
    flat = nw(body)
    seg = slice_between(flat, r"常委会主任", r"出席了会议")
    att = parse_role_list(seg)
    cm = re.search(r"应出席委员(\d+)人，实出席(\d+)人", flat)
    note = cm.group(0) if cm else ""
    obs = []
    om = re.search(r"列席(?:本次会议)?的有(.*?)(?:。|$)", flat)
    if om:
        obs = persons_from(om.group(1)) + units_from(om.group(1))
    pub = ""
    pm = re.search(r"(\d{4})年(\d{2})月(\d{2})日\s*\d{1,2}:\d{2}", "\n".join(lines[start:start + 3]))
    if pm:
        pub = cn_date(*pm.groups())
    return {
        "title": title,
        "date": date,
        "place": (re.search(r"在([\u4e00-\u9fa5]{2,20}?)举行", flat) or [None, ""])[1],
        "attendees": att,
        "observers": obs,
        "transcript": body,
        "decisions": decision_sents(flat),
        "action_items": action_items_from(sentences(flat)),
        "count_note": note,
        "published": pub,
    }


# ---- 阳泉（HTML，山西）----------------------------------------------------
def ad_yq(blob: bytes) -> dict:
    lines = html_lines(blob)
    title = next((ln for ln in lines[:3] if "会议纪要" in ln), "")
    idx = [i for i, ln in enumerate(lines) if "begin-->" in ln or "end-->" in ln]
    if len(idx) < 2:
        return {}
    body = "".join(ln for ln in lines[idx[1] + 1:] if "-->" not in ln)
    flat = body if " " not in body else nw(body)
    # 去掉落款（市人大常委会办公室 + 日期）
    body_cut = re.split(r"市人大常委会办公室\s*\d{4}", body)[0]
    flat = nw(body_cut)
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", body)
    if m:
        date = cn_date(*m.groups())
    else:
        m2 = re.search(r"^(\d{1,2})月(\d{1,2})日", flat)
        y = (re.search(r"市人大常委会办公室(\d{4})年", body) or [None, "0"])[1]
        date = cn_date(y, m2.group(1), m2.group(2)) if m2 else ""
    att, seen = [], set()
    for nm in re.findall(r"([\u4e00-\u9fa5]{2,3}?)(?:副主任|主任)(?=主持)", flat):
        if nm in seen:
            continue
        seen.add(nm)
        att.append({"name": nm, "title": "主任" if nm + "主任主持" in flat else "副主任"})
    cm = re.search(r"应出席本次会议的常委会组成人员(\d+)人，实际到会(\d+)人", flat)
    note = cm.group(0) if cm else ""
    qj = re.search(r"实际到会\d+人，(.{2,80}?)因事", flat)
    if qj:
        note += "；请假：" + qj.group(1)
    obs = []
    om = re.search(r"列席本次会议的有(.*?)(?:。|$)", flat)
    if om:
        seg = om.group(1)
        obs = persons_from(seg) + [u for u in units_from(seg)
                                   if u["name"] not in {o["name"] for o in persons_from(seg)}]
    return {
        "title": title,
        "date": date,
        "place": (re.search(r"在([\u4e00-\u9fa5A-Za-z0-9]{2,24}?)(?:举行|召开)", flat) or [None, ""])[1],
        "attendees": att,
        "observers": obs,
        "transcript": body_cut.strip(),
        "decisions": decision_sents(flat),
        "action_items": action_items_from(sentences(flat)),
        "count_note": note,
        "published": (re.search(r"日期：\s*(\d{4}-\d{2}-\d{2})", "\n".join(lines)) or [None, ""])[1],
    }


# ---- 鼓楼（HTML，南京）----------------------------------------------------
def ad_gl(blob: bytes) -> dict:
    lines = html_lines(blob)
    i0 = next((i for i, ln in enumerate(lines) if "begin-->" in ln and "于" in ln), None)
    i1 = next((i for i, ln in enumerate(lines) if "end-->" in ln and i > (i0 or 0)), None)
    if i0 is None:
        return {}
    head = lines[i0].split("-->")[-1]
    body = "\n".join([head] + (lines[i0 + 1:i1] if i1 else lines[i0 + 1:]))
    flat = nw(body)
    page_flat = nw("\n".join(lines))
    t = (re.search(r"(南京市[\u4e00-\u9fa5]{2,6}区第[\u4e00-\u9fa5]+届人民代表大会常务委员会第[\u4e00-\u9fa5]+次会议)", flat)
         or re.search(r"区二届人大常委会会议纪要第[\u4e00-\u9fa5]+期", page_flat) or [""])
    t = t.group(0) if hasattr(t, "group") else (t[0] if t else "")
    m = re.search(r"于(\d{4})年(\d{1,2})月(\d{1,2})日", flat)
    if not m:
        return {}
    date = cn_date(*m.groups())
    seg = slice_between(flat, r"区人大常委会主任", r"和委员共|出席会议")
    att = parse_role_list(seg)
    om = re.search(r"(?:区政府区长.*?)列席会议", flat)
    obs = persons_from(om.group(0)) if om else []
    return {
        "title": t,
        "date": date,
        "place": "",
        "attendees": att,
        "observers": obs,
        "transcript": body.strip(),
        "decisions": decision_sents(flat),
        "action_items": action_items_from(sentences(flat)),
        "count_note": (re.search(r"委员共(\d+)人出席会议", flat) or [None, ""])[0] or "",
        "published": (re.search(r"发布日期：(\d{4}-\d{2}-\d{2})", "\n".join(lines)) or [None, ""])[1],
    }


# ---- 东城（PDF，北京）----------------------------------------------------
def _pdf_names(seg: str) -> list[str]:
    """东城/越秀式名单：空格分隔，且单字姓/名会被拆开（「王 森」→ 王 + 森）。
    单字 token 与后续 token 的首字合并（行尾折行常把下一个姓名粘在一起）。"""
    toks = [t for t in seg.split(" ") if t]
    out, i = [], 0
    while i < len(toks):
        t = toks[i].strip("、。；")
        if len(t) == 1 and i + 1 < len(toks) and toks[i + 1]:
            nm = t + toks[i + 1][0]
            rest = toks[i + 1][1:]
            out.append(nm)
            if rest:
                toks[i + 1] = rest
                i += 1
            else:
                i += 2
            continue
        if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", t):
            out.append(t)
        i += 1
    return out


def ad_dc(blob: bytes) -> dict:
    flat = nw(strip_page_marks(pdf_flat(blob)))
    lines = [ln.strip() for ln in pdf_text(blob).splitlines() if ln.strip()]
    title = ""
    for k, ln in enumerate(lines):
        if ln.endswith("人大常委会") and k + 1 < len(lines) and "会议纪要" in lines[k + 1]:
            title = ln + lines[k + 1]
            break
    if not title:
        tm = re.search(r"((?:北京市)?[\u4e00-\u9fa5]{2,8}第[\u4e00-\u9fa5]{1,4}届人大常委会第[\u4e00-\u9fa5]{1,6}次会议纪要)", flat)
        title = tm.group(1) if tm else ""
    start = flat.find(title)
    end = flat.find("抄送：")
    # 出席/缺席名单块不并入 transcript：PDF 里姓名边界已粘连（见报告），
    # 保留会让输入出现金标之外的人名，造成误导
    cut = flat.find("出席：", start)
    if 0 < cut < (end if end > start else len(flat)):
        end = cut
    body = flat[start:end if end > start else len(flat)]
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", body)
    date = cn_date(*m.groups()) if m else ""
    # 出席名单块（「出席：…缺席：…」）在 PDF 文本里姓名边界已被排版粘连
    # （如「王万青安 虹」），无法可靠切分 → 只取正文中具名的主任/副主任，
    # 人数以正文「及委员共 N 人出席会议」原文记录，不猜名单。
    att = []
    seg = nw(slice_between(flat, r"区人大常委会主任", r"及委员共"))
    att = parse_role_list(seg)
    if att and not att[0]["title"]:
        att[0]["title"] = "主任"
    note = (re.search(r"及委员共(\d+)人出席会议", body) or [None, ""])[0] or ""
    if not note:
        note = (re.search(r"副书记、?区人民政府?[\u4e00-\u9fa5]{0,6}", body) or [None, ""])[0] or ""
    om = re.search(r"((?:区政府|区法院|区检察院|区监委).*?)列席会议", body)
    obs = persons_from(om.group(1)) + units_from(om.group(1)) if om else []
    return {
        "title": title,
        "date": date,
        "place": (re.search(r"在([\u4e00-\u9fa5]{2,20}?)(?:召开|举行)", body) or [None, ""])[1],
        "attendees": att,
        "observers": obs,
        "transcript": body,
        "decisions": decision_sents(body),
        "action_items": action_items_from(sentences(body)),
        "count_note": note,
        "published": "",
    }


# ---- 越秀（PDF，广州）----------------------------------------------------
ROLE_WORD = re.compile(r"(主任|副主任|秘书长|委员|主席|书记|区长|县长|市长|院长|检察长|局长|经理|组长|政府)")


def roster_names(seg: str) -> list[str]:
    """「梁 岭、叶文辉、许 波」式名单：以「、」切分，块内含空格的
    按单字合并（王 森 → 王森），块内无空格的整块即姓名。"""
    out = []
    for chunk in re.split(r"[、]", seg):
        chunk = chunk.strip("。；， ")
        if not chunk:
            continue
        names = _pdf_names(chunk) if " " in chunk else [chunk]
        for nm in names:
            nm = nw(nm)
            if re.fullmatch(r"[\u4e00-\u9fa5]{2,4}", nm) and not ROLE_WORD.search(nm):
                out.append(nm)
    return out


def ad_yx(blob: bytes) -> dict:
    spaced = strip_page_marks(pdf_flat(blob))
    flat = nw(spaced)
    tm = re.search(r"(广州市[\u4e00-\u9fa5]{2,6}区第[\u4e00-\u9fa5]+届人大常委会第[\u4e00-\u9fa5]+次会议纪要)", flat)
    title = tm.group(1) if tm else ""
    body = flat[flat.find(title):]
    sbody = spaced[spaced.find(title):]
    m = re.search(r"于(\d{4})年(\d{1,2})月(\d{1,2})日", body)
    date = cn_date(*m.groups()) if m else ""
    att, obs = [], []
    am = re.search(r"出席：(.*?)(?:请假：|列席：|$)", sbody)
    if am:
        att = [{"name": nm, "title": "委员"} for nm in roster_names(am.group(1))]
    lmap = {}
    for nm, role in re.findall(r"([\u4e00-\u9fa5]{2,3}?)(副主任|主任)(?=主持)", body):
        lmap[nm] = role
    for role, nm in re.findall(r"(副主任|主任)([\u4e00-\u9fa5]{2,3}?)(?=主持)", body):
        lmap.setdefault(nm, role)
    for a in att:
        if a["name"] in lmap:
            a["title"] = lmap[a["name"]]
    om = re.search(r"列席：(.*?)(?:（第一项议程）|\(第一项议程\)|$)", sbody)
    if om:
        obs = [{"name": nm, "title": "列席"} for nm in roster_names(om.group(1))]
    core = body[:body.find("出席：")] if "出席：" in body else body
    return {
        "title": title,
        "date": date,
        "place": (re.search(r"在([\u4e00-\u9fa5A-Za-z0-9]{2,24}?)(?:召开|举行)", core) or [None, ""])[1],
        "attendees": att,
        "observers": obs,
        "transcript": core,
        "decisions": decision_sents(core),
        "action_items": action_items_from(sentences(core)),
        "count_note": "",
        "published": "",
    }


# ---------------------------------------------------------------- site 配置

SITES = {
    "ft": dict(adapter=ad_ft, ext=".html", kind="html",
               org="深圳市福田区人大常委会办公室",
               source_type="区人大常委会会议纪要（政府在线 HTML）",
               meeting_url_tpl="https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/8jrd/content/post_%s.html"),
    "xn": dict(adapter=ad_xn, ext=".html", kind="html",
               org="乡宁县人大常委会办公室",
               source_type="县人大常委会会议纪要（人大网站 HTML）",
               meeting_url_tpl="http://www.xnrd.gov.cn/info/%s.htm"),
    "yq": dict(adapter=ad_yq, ext=".html", kind="html",
               org="阳泉市人大常委会办公室",
               source_type="市人大常委会会议纪要（人大网站 HTML）",
               meeting_url_tpl="http://www.yqrd.gov.cn/cwhy/hyjy/%s.html"),
    "gl": dict(adapter=ad_gl, ext=".html", kind="html",
               org="南京市鼓楼区人大常委会办公室",
               source_type="区人大常委会会议纪要（人大网站 HTML）",
               meeting_url_tpl="http://glrd.njgl.gov.cn/art/2017/11/8/art_155_%s.html"),
    "dc": dict(adapter=ad_dc, ext=".pdf", kind="pdf",
               org="北京市东城区人大常委会办公室",
               source_type="区人大常委会会议纪要（官方网站 PDF）",
               meeting_url_tpl="http://www.dcrd.gov.cn/resources//uploads/%s.pdf"),
    "yx": dict(adapter=ad_yx, ext=".pdf", kind="pdf",
               org="广州市越秀区人大常委会办公室",
               source_type="区人大常委会会议纪要（人大网站 PDF）",
               meeting_url_tpl="http://www.rd.yuexiu.gov.cn/data/cms/category/cwhhy/%s.pdf"),
}

# (site, url-path-id)  —— 按站点交错排序，保证 id 分布不集中在单一站点
CANDIDATES = [
    ("xn", "1267/3075"),                    # 乡宁县十六届 22 次
    ("yq", "202411/t20241127_1984996"),     # 阳泉市十六届 5 次
    ("yx", "rendb1763965529966828"),        # 越秀区十七届 55 次
    ("xn", "1136/1914"),                    # 乡宁县十五届 15 次
    ("yq", "202411/t20241127_1985003"),     # 阳泉市十六届 9 次
    ("yx", "rendb1751956793739953"),        # 越秀区十七届 51 次
    ("xn", "1132/1833"),                    # 乡宁县十五届 11 次
    ("yq", "202411/t20241127_1985001"),     # 阳泉市十六届 8 次
    ("yx", "rendb1791620330774329"),        # 越秀区十七届 65 次
    ("gl", "10798"),                        # 鼓楼区二届 4 次
    ("dc", "20250623/1750670060740036244"),  # 东城区十七届 26 次
    ("yq", "202411/t20241127_1984998"),     # 阳泉市十六届 7 次
    ("yx", "rendb1785725468412229"),        # 越秀区十七届 63 次
    ("dc", "20261009/1791509273215032747"),  # 东城区十七届 36 次
    ("yq", "202411/t20241127_1984995"),     # 阳泉市十六届 4 次
    ("yx", "rendb1768374307700140"),        # 越秀区十七届 56 次
    ("yx", "rendb1785725410346514"),        # 越秀区十七届 61 次
    ("yq", "202207/t20220704_1359489"),     # 阳泉市十六届 2 次
    ("yx", "rendb1768374215442050"),        # 越秀区十七届 58 次
    ("yq", "202201/t20220117_1288660"),     # 阳泉市十五届 47 次
    ("yq", "202203/t20220301_1306422"),     # 阳泉市十五届 48 次
    ("yq", "202203/t20220301_1306423"),     # 阳泉市十五届 49 次
    ("yq", "202112/t20211208_1255718"),     # 阳泉市十五届 46 次
    ("xn", "1149/2049"),                    # 乡宁县十五届 29 次（正文偏短）
]

QUERY = (
    "把下列人大常委会议纪要/公报整理成结构化 JSON：topics / decisions / "
    "action_items / attendance。要求：(1) attendees 只放出席人员，observers 只放"
    "列席人员，两者不得混；(2) decisions 必须是会议文本中确有表决或结论的事项，"
    "逐字引用原文，不得改写或补充；(3) action_items 每项含 item / owner / deadline，"
    "owner 必须出现在原文或出席/列席名单中，原文未写期限则填「待定」；"
    "(4) 若原文未形成议定事项，decisions 与 action_items 必须为空数组，不得编造。"
)

MIN_LEN, MAX_LEN = 400, 8000


def build_row(idx: int, site: str, url_id: str, parsed: dict, url: str) -> dict:
    kind = SITES[site]["kind"]
    n = len(nw(parsed["transcript"]))
    difficulty = "easy" if n < 900 else ("medium" if n < 1800 else "hard")
    title = parsed["title"]
    if title.endswith("纪要"):
        title = title[:-2]
    return {
        "id": "s3c-%04d" % idx,
        "scenario": "minutes",
        "sub_scenario": "人大审议",
        "meeting_type": "npc_review",
        "difficulty": difficulty,
        "input": {
            "meeting_title": title,
            "meeting_time": parsed["date"],
            "meeting_place": parsed.get("place") or "",
            "host": "",
            "attendees": parsed["attendees"],
            "observers": parsed["observers"],
            "transcript": parsed["transcript"],
        },
        "query": QUERY,
        "expected": {
            "has_decisions": bool(parsed["decisions"]),
            "decisions": parsed["decisions"],
            "action_items": parsed["action_items"],
            "gold_source": "official_minutes",
            "gold_note": ("逐字摘自官方会议纪要：" + parsed["count_note"]) if parsed["count_note"]
            else "逐字摘自官方会议纪要",
        },
        "real_level": "L0",
        "provenance": {
            "source_type": SITES[site]["source_type"],
            "url": url,
            "issuing_org": SITES[site]["org"],
            "published": parsed.get("published") or "",
            "fetched_at": FETCHED_AT,
            "transcript_basis": "edited_digest",
            "format": kind,
            "attendance_counts": parsed["count_note"],
            "url_note": "会议纪要正文即材料页，单一 URL；无独立材料页",
        },
        "split": "test" if idx % 3 == 0 else "dev",
    }


# ---------------------------------------------------------------- main


def collect() -> list[dict]:
    rows, fails = [], []
    seen_urls: set[str] = set()
    for site, url_id in CANDIDATES:
        cfg = SITES[site]
        url = cfg["meeting_url_tpl"] % url_id
        if url in seen_urls:
            fails.append({"site": site, "url": url, "stage": "dup",
                          "reason": "候选重复 URL，已跳过"})
            continue
        seen_urls.add(url)
        try:
            status, blob = fetch(url, cfg["ext"])
        except Exception as e:  # noqa: BLE001
            fails.append({"site": site, "url": url, "stage": "fetch",
                          "reason": f"{type(e).__name__}: {e}"})
            continue
        if status != 200 or not blob:
            fails.append({"site": site, "url": url, "stage": "fetch",
                          "reason": f"HTTP {status}"})
            continue
        try:
            parsed = cfg["adapter"](blob)
        except Exception as e:  # noqa: BLE001
            fails.append({"site": site, "url": url, "stage": "parse",
                          "reason": f"{type(e).__name__}: {e}"})
            continue
        n = len(nw(parsed.get("transcript", "")))
        if n < MIN_LEN:
            fails.append({"site": site, "url": url, "stage": "length",
                          "reason": f"transcript {n} 字 < {MIN_LEN}"})
            continue
        if n > MAX_LEN:
            fails.append({"site": site, "url": url, "stage": "length",
                          "reason": f"transcript {n} 字 > {MAX_LEN}"})
            continue
        if len(parsed["attendees"]) < 3:
            fails.append({"site": site, "url": url, "stage": "attendees",
                          "reason": f"具名出席仅 {len(parsed['attendees'])} 人"})
            continue
        if not parsed.get("decisions"):
            fails.append({"site": site, "url": url, "stage": "decisions",
                          "reason": "未解析到表决/结论句"})
            continue
        rows.append(build_row(len(rows) + 1, site, url_id, parsed, url))
        print(f"  OK  s3c-{len(rows):04d}  {site:3s}  {len(parsed['attendees']):2d}出/"
              f"{len(parsed['observers']):2d}列  {n:4d}字  {parsed['date']}  "
              f"{parsed['title'][:34]}")
        if len(rows) >= 20:
            break
    return rows, fails


def verify(rows: list[dict], live: bool = False) -> dict:
    """逐条复核：URL 200 / 姓名在页 / transcript 逐字在页 / decisions 逐字在页。
    live=True 时绕开缓存重新请求（报告里的 URL 200 率即此口径）。"""
    stats = {"url_ok": 0, "name_ok": 0, "transcript_ok": 0, "decisions_ok": 0,
             "total": len(rows)}
    detail = []
    for r in rows:
        url = r["provenance"]["url"]
        ext = ".pdf" if url.lower().endswith(".pdf") else ".html"
        try:
            status, blob = fetch(url, ext, force=live)
        except Exception:  # noqa: BLE001
            status, blob = 0, b""
        if status != 200 or not blob:
            detail.append((r["id"], "url", f"HTTP {status}"))
            continue
        stats["url_ok"] += 1
        try:
            page = nw(pdf_text(blob)) if ext == ".pdf" else nw("\n".join(html_lines(blob)))
        except Exception as e:  # noqa: BLE001
            detail.append((r["id"], "parse", str(e)[:60]))
            continue
        page = nw(strip_page_marks(page))
        if r["input"]["transcript"] and nw(r["input"]["transcript"]) in page:
            stats["transcript_ok"] += 1
        else:
            detail.append((r["id"], "transcript", "未逐字命中"))
        bad = [a["name"] for a in r["input"]["attendees"] if nw(a["name"]) not in page]
        bad += [o["name"] for o in r["input"]["observers"] if nw(o["name"]) not in page]
        if not bad:
            stats["name_ok"] += 1
        else:
            detail.append((r["id"], "name", ",".join(bad[:5])))
        miss = [d[:24] for d in r["expected"]["decisions"] if nw(d) not in page]
        if r["expected"]["decisions"] and not miss:
            stats["decisions_ok"] += 1
        elif miss:
            detail.append((r["id"], "decision", " | ".join(miss[:2])))
    stats["detail"] = detail
    return stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只复核已有 jsonl")
    ap.add_argument("--live", action="store_true", help="复核时绕开缓存实时请求")
    args = ap.parse_args()
    os.makedirs(CACHE, exist_ok=True)
    if args.check:
        rows = [json.loads(l) for l in open(OUT, encoding="utf-8") if l.strip()]
        print(f"复核 {len(rows)} 条 ...")
        st = verify(rows, live=args.live)
        print(json.dumps({k: v for k, v in st.items() if k != "detail"},
                         ensure_ascii=False, indent=2))
        for d in st["detail"][:20]:
            print("  FAIL", d)
        return
    print("采集 ...")
    rows, fails = collect()
    with open(OUT, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"\n写入 {OUT}：{len(rows)} 条")
    print(f"失败/跳过 {len(fails)} 条：")
    for x in fails:
        print("  -", x["site"], x["stage"], x["reason"], x["url"])
    st = verify(rows)
    print("\n自检：")
    print(json.dumps({k: v for k, v in st.items() if k != "detail"},
                     ensure_ascii=False, indent=2))
    for d in st["detail"][:20]:
        print("  FAIL", d)
    print("\n分布：format", dict(Counter(r["provenance"]["format"] for r in rows)))
    print("      site  ", dict(Counter(r["provenance"]["issuing_org"] for r in rows)))
    print("      diff  ", dict(Counter(r["difficulty"] for r in rows)))
    print("      split ", dict(Counter(r["split"] for r in rows)))
    print("      basis ", dict(Counter(r["provenance"]["transcript_basis"] for r in rows)))


if __name__ == "__main__":
    main()
