# -*- coding: utf-8 -*-
"""S3a 采集器：政府新闻发布会文字实录 -> S3 合同评测集（s3a）

规则见 S3-CONTRACT-SPEC.md / EVAL-RULES.md：
- 只采政府公开网站静态 HTML，逐条落 URL，实际 HTTP 200 打开过；
- transcript 逐字取自页面正文（不做摘要/改写/生成），只允许「尾部截断」；
- attendees 姓名必须能在页面正文中找到（自检）；
- has_decisions=false，decisions/action_items 为空数组。

用法：
  python s3a_collect.py --probe      # 只打印候选页解析结果，不写数据集
  python s3a_collect.py --build      # 采集 + 写 s3a-eval-set-v1.jsonl
  python s3a_collect.py --verify     # 校验已生成数据集（含实时 URL 200 重抓）
"""
import os
import re
import sys
import json
import time
import hashlib
import argparse
import datetime
import urllib.parse
from html import unescape

import requests
import urllib3

urllib3.disable_warnings()

ROOT = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(ROOT, '_cache', 's3a')
OUT_JSONL = os.path.join(ROOT, 's3a-eval-set-v1.jsonl')
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
      '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
HEADERS = {'User-Agent': UA,
           'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
           'Accept-Language': 'zh-CN,zh;q=0.9,en;q=0.8'}
MIN_INTERVAL = 0.6          # 单站请求间隔下限（要求 >=0.5s）
TIMEOUT = 30

_last_hit = {}              # host -> monotonic ts
_RAW = {}                   # url -> 原始字节（供 verify 做 UTF-8 严格解码检查）
STATS = {'http': 0, 'cache': 0, 'fail': 0}


# --------------------------------------------------------------------------
# 抓取（带磁盘缓存 + 单站限速）
# --------------------------------------------------------------------------
def _throttle(url):
    host = urllib.parse.urlparse(url).netloc
    now = time.monotonic()
    prev = _last_hit.get(host)
    if prev is not None:
        wait = MIN_INTERVAL - (now - prev)
        if wait > 0:
            time.sleep(wait)
    _last_hit[host] = time.monotonic()


def cache_path(url):
    h = hashlib.md5(url.encode('utf-8')).hexdigest()
    return os.path.join(CACHE, h + '.html')


def fetch(url, use_cache=True):
    """返回 (html, status)。缓存命中记为已验证，status=200。"""
    os.makedirs(CACHE, exist_ok=True)
    cp = cache_path(url)
    meta = cp + '.json'
    if use_cache and os.path.exists(cp) and os.path.exists(meta):
        with open(meta, 'r', encoding='utf-8') as f:
            m = json.load(f)
        if m.get('status') == 200:
            with open(cp, 'rb') as f:
                raw = f.read()
            _RAW[url] = raw
            STATS['cache'] += 1
            return decode(raw, m.get('encoding')), 200
    _throttle(url)
    last = None
    for attempt in range(4):
        try:
            r = requests.get(url, headers=HEADERS, timeout=TIMEOUT,
                             verify=False, allow_redirects=True)
            STATS['http'] += 1
            enc = r.encoding if r.encoding and r.encoding.lower() != 'iso-8859-1' else None
            if not enc:
                enc = r.apparent_encoding or 'utf-8'
            html = decode(r.content, enc)
            _RAW[url] = r.content
            complete = bool(re.search(r'(?i)</html\s*>', html))
            if r.status_code == 200 and len(r.content) > 1000:
                with open(cp, 'wb') as f:
                    f.write(r.content)
                with open(meta, 'w', encoding='utf-8') as f:
                    json.dump({'url': url, 'status': 200, 'encoding': enc,
                               'bytes': len(r.content), 'complete': complete,
                               'fetched_at': datetime.datetime.now().isoformat(timespec='seconds')},
                              f, ensure_ascii=False)
            if r.status_code == 200 and not complete:
                # 响应被截断（站点偶发半包），丢弃并重试
                time.sleep(1.2 * (attempt + 1))
                continue
            return html, r.status_code
        except Exception as e:          # noqa: BLE001
            last = e
            STATS['fail'] += 1
            time.sleep(1.5 * (attempt + 1))
    return '', 0


def decode(raw, enc):
    try:
        return raw.decode(enc or 'utf-8', errors='replace')
    except (LookupError, UnicodeDecodeError):
        return raw.decode('utf-8', errors='replace')


# --------------------------------------------------------------------------
# 文本抽取
# --------------------------------------------------------------------------
BLOCK_TAGS = ('p', 'div', 'br', 'tr', 'li', 'h1', 'h2', 'h3', 'h4', 'h5',
              'section', 'article', 'td', 'table', 'dd', 'dt')


def html_to_lines(html):
    """HTML -> 行列表（保留空行，便于按行号切片）。"""
    s = re.sub(r'(?is)<(script|style|noscript)[^>]*>.*?</\1>', '', html)
    s = re.sub(r'(?is)<!--.*?-->', '', s)
    for tag in BLOCK_TAGS:
        s = re.sub(r'(?i)<%s\b[^>]*>' % tag, '\n', s)
        s = re.sub(r'(?i)</%s\s*>' % tag, '\n', s)
    s = re.sub(r'<[^>]+>', '', s)
    s = unescape(s)
    s = s.replace('\u3000', ' ').replace('\xa0', ' ').replace('\r', '')
    lines = []
    for ln in s.split('\n'):
        ln = re.sub(r'[ \t\f\v]+', ' ', ln).strip()
        lines.append(ln)
    return lines


def lines_to_text(lines):
    return '\n'.join(lines)


def flat(s):
    return re.sub(r'\s+', '', s)


def slice_region(html, start_pat, end_pats=(), tag_hint=None):
    """在页面行序列中定位起点（正则）与终点，返回连续切片文本。"""
    lines = html_to_lines(html)
    si = None
    for i, ln in enumerate(lines):
        if re.search(start_pat, ln):
            si = i
            break
    if si is None:
        return None, lines
    ei = len(lines)
    for j in range(si + 1, len(lines)):
        if any(re.search(p, lines[j]) for p in end_pats):
            ei = j
            break
    return lines_to_text(lines[si:ei]).strip('\n'), lines


DATE_CN = re.compile(r'(20\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日')
DATE_ISO = re.compile(r'(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})')


def norm_date(text):
    if not text:
        return ''
    m = DATE_CN.search(text) or DATE_ISO.search(text)
    if not m:
        return ''
    y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    try:
        return datetime.date(y, mo, d).isoformat()
    except ValueError:
        return ''


SPEAKER_LINE = re.compile(r'^[\u4e00-\u9fa5A-Za-z0-9（）()·、\s]{2,40}[：:]\s*$')
SPEAKER_BRACKET = re.compile(r'^【[\u4e00-\u9fa5A-Za-z0-9·\s]{2,12}】')


def is_speaker_line(ln):
    if not ln or len(ln) > 46:
        return False
    if SPEAKER_BRACKET.match(ln):
        return True
    if not SPEAKER_LINE.match(ln):
        return False
    head = re.split(r'[：:]', ln)[0].strip()
    # 排除「时 间/地 点/主持人/嘉宾/主题/发布人」等表头与通用词组
    if re.search(r'(时\s*间|地\s*点|主持|嘉\s*宾|主题|发布人|来源|编辑|责任|电话|地址)', head):
        return False
    return True


TAIL_PATS = [
    r'^(往期回顾|相关链接|相关阅读|附件|扫一扫|分享到|打印本?页|关闭窗口|上一篇|下一篇)',
    r'^(责任编辑|编辑|来源\s*[：:]|供稿|校对|审核\s*[：:])',
    r'^(网站标识码|主办单位|承办单位|版权所有|公安备案|政府网站标识|郑重声明|网站声明|网站地图)',
    r'^(河北省人民政府|青海省人民政府|江苏省人民政府|郑州市人民政府新闻办公室)$',
    r'^(新闻发布会现场|摄影|摄像|记者\s*\d)',
    r'^(首页|简|繁|EN|无障碍)',
    r'^(邮编|地址\s*[：:]|联系电话|技术支持)',
    r'(ICP备|公网安备|违法和不良信息)',
]


def trim_tail(text):
    lines = text.split('\n')
    while lines:
        t = lines[-1].strip()
        if not t or any(re.search(p, t) for p in TAIL_PATS) or len(t) <= 2:
            lines.pop()
            continue
        break
    return '\n'.join(lines)


# --------------------------------------------------------------------------
# 站点适配器：每个返回 raw dict（字段尽量全，缺失留空）
# --------------------------------------------------------------------------
def parse_hebei_wjs(html, url):
    """河北省卫健委转载的国家级发布会文字实录：表头 时 间/地 点/主持人/嘉 宾。"""
    lines = html_to_lines(html)
    title = ''
    m = re.search(r'<meta[^>]+name="ArticleTitle"[^>]+content="([^"]*)"', html, re.I)
    if m:
        title = unescape(m.group(1)).strip()
    if not title:
        m = re.search(r'<title[^>]*>(.*?)</title>', html, re.S)
        title = re.sub(r'---.*$', '', unescape(m.group(1))).strip() if m else ''

    # 正文容器：#zoom
    region = _div_by_id(html, 'zoom') or html
    rl = html_to_lines(region)

    # 正文发言人标签「职务 姓名：」——用来消歧嘉宾名单里姓名与职务的切分
    body_titles = {}
    for ln in rl:
        mm = re.match(r'^(.{4,60}?)[ 　\u2002\u2003]+([\u4e00-\u9fa5]{2,4})[：:]\s*$', ln)
        if mm:
            body_titles[_nows(mm.group(1))] = _nows(mm.group(2))

    def field(label):
        for ln in rl:
            mm = re.match(r'^\s*%s\s*[：:]\s*(.*)$' % label, ln)
            if mm:
                return mm.group(1).strip()
        return ''

    t_raw = field(r'时\s*间')
    p_raw = field(r'地\s*点')
    host_raw = field(r'主持\s*人')
    attendees = _parse_guest_block(rl, r'嘉\s*宾', body_titles)

    # 正文自首个发言人标记起
    si = None
    for i, ln in enumerate(rl):
        if is_speaker_line(ln) and i > 2:
            si = i
            break
    if si is None:
        return None
    body = lines_to_text(rl[si:])
    body = trim_tail(body)
    host = ''
    if host_raw:
        nm, rest = _split_guest(host_raw, body_titles)
        host = ('%s（%s）' % (nm, rest)) if nm and rest else _nows(host_raw)
    pub = ''
    m = re.search(r'<meta[^>]+name="PubDate"[^>]+content="([^"]*)"', html, re.I)
    if m:
        pub = norm_date(m.group(1))
    src = ''
    m = re.search(r'<meta[^>]+name="ContentSource"[^>]+content="([^"]*)"', html, re.I)
    if m:
        src = unescape(m.group(1)).replace('\u200b', '').strip()
    return {'title': title, 'date': norm_date(t_raw) or pub, 'place': p_raw,
            'host': host, 'attendees': attendees, 'transcript': body,
            'published': pub, 'issuer': src, 'page_text': lines_to_text(lines)}


def parse_qhio(html, url):
    """青海省新闻办发布会（青海新闻网）：'姓名：' 逐段实录，导语点名嘉宾。"""
    lines = html_to_lines(html)
    title = ''
    m = re.search(r'<title[^>]*>(.*?)</title>', html, re.S)
    if m:
        title = re.sub(r'-[^-]*$', '', unescape(m.group(1))).strip()
        title = re.sub(r'\s*[-_|—]\s*(青海省新闻办|青海新闻网)\s*$', '', title).strip()
    rl = lines
    # 发布时间
    date = ''
    for ln in rl:
        if ln.startswith('发布时间'):
            date = norm_date(ln)
            break
    # 导语（发布会举行说明）行
    lead = ''
    si = None
    for i, ln in enumerate(rl):
        if is_speaker_line(ln) and i > 5:
            si = i
            break
    if si is None:
        return None
    # 导语/出席说明：首位发言人行之前的一段连续文字（含「由……主持」句）
    lead = '\n'.join(x for x in rl[max(0, si - 20):si] if x)
    host_name = re.split(r'[：:]', rl[si])[0].strip()
    attendees = _attendees_from_lead(lead)
    # 会议日期：优先取「…举行…」句里的 M月D日（年份取发布时间年份）
    mdate = ''
    mtxt = '\n'.join(x for x in rl[max(0, si - 60):si] if x).replace('\n', '')
    # 取「…举行/召开…新闻发布会」之前最近的一个日期，避免误用页面发布时间
    ms = re.search(r'(?:举行|召开)[^。]{0,40}?新闻发布会', mtxt)
    left = mtxt[:ms.start()] if ms else mtxt
    cand = re.findall(r'(\d{1,2})月(\d{1,2})日?', left)
    if not cand:
        cand = re.findall(r'(\d{1,2})月(\d{1,2})日?', mtxt)
    if cand and date:
        y = int(date[:4])
        mo, dd = cand[-1]
        try:
            mdate = datetime.date(y, int(mo), int(dd)).isoformat()
        except ValueError:
            mdate = ''
    if not mdate:
        mdate = date
    # 主持人：首位发言人，其开场白含「欢迎」
    host = ''
    speech = '\n'.join(rl[si + 1: si + 14])
    if '欢迎' in speech[:200] and host_name:
        host = host_name
        attendees = [a for a in attendees if a['name'] != host_name]
    # 主持人职务：导语里「发布会由……副主任田春元主持」形式（在更宽的窗口里找）
    if host and host_name:
        mm = re.search(r'由(.{2,50}?)' + re.escape(host_name) + r'主持', mtxt)
        if mm:
            host = '%s（%s）' % (host_name, re.sub(r'^[^：:]*[：:]', '', mm.group(1)).strip())
    body = trim_tail(lines_to_text(rl[si:]))
    return {'title': title, 'date': mdate, 'place': '', 'host': host,
            'attendees': attendees, 'transcript': body, 'published': date,
            'issuer': '青海省人民政府新闻办公室', 'page_text': lines_to_text(lines)}


def parse_jiangsu(html, url):
    """江苏省政府新闻发布会：'时间：YYYY-MM-DD'；发言人 '姓名（职务）'。"""
    lines = html_to_lines(html)
    title = ''
    m = re.search(r'<title[^>]*>(.*?)</title>', html, re.S)
    if m:
        title = re.sub(r'^\s*江苏省人民政府\s*', '', unescape(m.group(1))).strip()
        title = re.sub(r'^往期回顾\s*', '', title).strip()
    date = ''
    for ln in lines:
        if re.match(r'^时间[：:]', ln):
            date = norm_date(ln)
            break
    spk = re.compile(r'^([\u4e00-\u9fa5]{2,4})（([^）]{2,40})）\s*[：:]')
    si = None
    for i, ln in enumerate(lines):
        if spk.match(ln):
            si = i
            break
    if si is None:
        return None
    transcript_lines = lines[si:]
    body = trim_tail(lines_to_text(transcript_lines))
    attendees, host = [], ''
    # 「姓名（职务）」形态
    seen = []
    for ln in lines[si:]:
        mm = spk.match(ln)
        if mm and mm.group(1) not in seen:
            seen.append(mm.group(1))
            attendees.append({'name': mm.group(1), 'title': mm.group(2)})
    # 尾部图注「省交通运输厅副厅长 尹红亮」补全未在发言标记中出现的嘉宾
    for ln in lines[si:]:
        mm = re.match(r'^(.{4,28}?(?:长|任|员|记|席|师)) ([\u4e00-\u9fa5]{2,4})$', ln)
        if mm and mm.group(2) not in seen:
            seen.append(mm.group(2))
            attendees.append({'name': mm.group(2), 'title': mm.group(1)})
    if attendees:
        # 首位发言人若职责含「办公厅/新闻办/新闻发言人」视为主持人
        h = attendees[0]
        if re.search(r'(办公厅|新闻办|宣传部|新闻发言人)', h['title']):
            host = '%s（%s）' % (h['name'], h['title'])
            attendees = attendees[1:]
    return {'title': title, 'date': date, 'place': '', 'host': host,
            'attendees': attendees, 'transcript': body, 'published': date,
            'issuer': '江苏省人民政府办公厅', 'page_text': lines_to_text(lines)}


def parse_hebei_gov(html, url):
    """河北省政府门户「省政府新闻办…新闻发布会文字实录」。"""
    lines = html_to_lines(html)
    title = ''
    m = re.search(r'<title[^>]*>(.*?)</title>', html, re.S)
    if m:
        title = unescape(m.group(1)).strip()
    date = ''
    for i, ln in enumerate(lines):
        if re.match(r'^20\d{2}年\d{1,2}月\d{1,2}日$', ln):
            date = norm_date(ln)
            break
    si = None
    for i, ln in enumerate(lines):
        if is_speaker_line(ln) and i > 20:
            si = i
            break
    if si is None:
        return None
    body = trim_tail(lines_to_text(lines[si:]))
    # 嘉宾：图注「职务+姓名。周颖 摄」（姓名职务均逐字取自页面）
    attendees, seen = [], set()
    for ln in lines[: si + 200]:
        if not ln.endswith('摄') or '。' not in ln:
            continue
        left = ln.split('。')[0].strip()
        mm = re.match(r'^(.{2,44}?(?:长|任|员|记|席|师))([\u4e00-\u9fa5]{2,3})$', left)
        if not mm:
            continue
        ctitle, name = mm.group(1).strip(), mm.group(2)
        if not re.search(r'(厅|局|委|办|部|院|中心|政府|党委|党组|处|科|室)', ctitle):
            continue
        if name not in seen:
            seen.add(name)
            attendees.append({'name': name, 'title': ctitle})
    host = ''
    first = _nows(re.split(r'[：:]', lines[si])[0])
    a = next((x for x in attendees if x['name'] == first), None)
    if a is None:
        # 主持人可能只在正文首行以「职务+姓名：」出现
        mm = re.match(r'^(.{2,44}?(?:长|任|员|记|席|师))([\u4e00-\u9fa5]{2,3})$', first)
        if mm:
            a = {'name': mm.group(2), 'title': mm.group(1)}
            attendees.insert(0, a)
            seen.add(a['name'])
    if a:
        host = '%s（%s）' % (a['name'], a['title'])
        attendees = [x for x in attendees if x['name'] != a['name']]
    return {'title': title, 'date': date, 'place': '', 'host': host,
            'attendees': attendees, 'transcript': body, 'published': date,
            'issuer': '河北省人民政府新闻办公室', 'page_text': lines_to_text(lines)}


# --------------------------------------------------------------------------
# 解析小工具
# --------------------------------------------------------------------------
def _div_by_id(html, elem_id):
    m = re.search(r'(?is)<div[^>]+id="%s"[^>]*>(.*?)(?=<div[^>]+class="(?:footer|foot|con-link)|</body>)' % re.escape(elem_id), html)
    return m.group(1) if m else ''


def _first_name(s):
    m = re.match(r'^([\u4e00-\u9fa5]{2,4})', s.strip())
    return m.group(1) if m else ''


def _nows(s):
    return re.sub(r'\s+', '', s or '')


def _name_title_loose(s):
    """'张朔嘉 中共巩义市委副书记…' / '胡 鹏 中共郑州市委宣传部一级调研员'。"""
    s = (s or '').strip()
    parts = s.split(' ')
    first = _nows(parts[0]) if parts else ''
    if 2 <= len(first) <= 4 and len(parts) > 1:
        rest = ''.join(parts[1:]).strip()
        if rest:
            return first, rest
    return _split_name_title(s)


ORG_FIRST = set('国家中北上天重河山辽吉黑江浙安福江山湖广海四贵云陕甘青宁新内西首省市县区自大医科院所学协银保证基总办委管监集公中人财商发农机交水生态应市统海税铁民药医社文气地海能烟邮体新广外出国防公利民住自农中医疾控党政协法检集')
ROLE_END = re.compile(r'(主任|副主任|处长|副处长|局长|副局长|厅长|副厅长|部长|副部长|书记|副书记|市长|副市长|县长|副县长|区长|副区长|院长|副院长|所长|副所长|校长|副校长|研究员|副研究员|医师|药师|护师|技师|巡视员|调研员|参事|专员|主席|副主席|委员|秘书|主管|负责人|经理|总监|总编|记者|组长|队长|站长|厂长|行长|处长|科长|司长|副司长|检察长|庭长|馆长|社长|台长|署长|监事|董事|干事|辅导员|教练|工程师|经济师|会计师|统计师|审计师|编辑|主任医师)$')


def _split_name_title(s):
    """从『姓名 职务』行里分离姓名与职务。

    页面排版不统一：姓名与职务间可能是 1 个空格、多个 EN SPACE 或全角空格，
    两字姓名内部还会有对齐空格。故先去掉所有空白，再按 2/3/4 字姓名试探，
    要求剩余部分以机构名开头且以职务名结尾（两个约束同时成立才算命中）。
    """
    s = _nows(s)
    if len(s) < 5:
        return '', ''
    for k in (2, 3):
        if len(s) <= k + 3:
            break
        name, title = s[:k], s[k:]
        if not re.match(r'^[\u4e00-\u9fa5]{%d}$' % k, name):
            continue
        if title[0] not in ORG_FIRST:
            continue
        if ROLE_END.search(title) and len(title) >= 4:
            return name, title
    return '', ''


def _parse_guest_block(lines, label_pat, body_titles=None):
    """解析『嘉 宾：A 职务 /   B 职务 / …』多行块（可跨空行）。

    body_titles: 正文「职务 姓名：」标签推出的 职务->姓名 映射，用于消歧姓名长度。
    """
    out = []
    started = False
    for idx, ln in enumerate(lines):
        m = re.match(r'^\s*%s\s*[：:]\s*(.*)$' % label_pat, ln)
        if m:
            started = True
            nm, ti = _split_guest(m.group(1).strip(), body_titles)
            if nm:
                out.append({'name': nm, 'title': ti})
            continue
        if started:
            t = ln.strip()
            if not t:
                continue
            if is_speaker_line(t):
                break
            nm, ti = _split_guest(t, body_titles)
            if nm and len(ti) >= 3 and not re.match(r'^[（(]', ti):
                out.append({'name': nm, 'title': ti})
            else:
                break
    return out


def _split_guest(line, body_titles=None):
    """嘉宾行『姓名 职务』：优先用正文标签消歧，其次按 2/3 字姓名试探。"""
    s = _nows(line)
    if len(s) < 5:
        return '', ''
    if body_titles:
        for k in (2, 3):
            t = s[k:]
            if t in body_titles and body_titles[t] == s[:k]:
                return s[:k], t
        for k in (2, 3):
            if s[k:] in body_titles:
                return s[:k], s[k:]
    return _split_name_title(line)


def _attendees_from_lead(lead):
    """从导语/出席说明中抽「职务+姓名」；姓名与职务均逐字取自页面。"""
    out = []
    if not lead:
        return out
    for raw in re.split(r'[，。；：\n]', (lead or '').replace('\n', '')):
        seg = raw.strip()
        seg = re.sub(r'^(?:我们很高兴)?(?:邀请到?|出席今天发布会的还有|出席发布会的有|出席今天发布会的有)', '', seg)
        seg = re.sub(r'(先生|女士)$', '', seg)
        seg = re.sub(r'(介绍有关情况|介绍相关情况|介绍情况|出席发布会|参加发布会|等)[^，。]*$', '', seg)
        if len(seg) < 6:
            continue
        m = re.match(r'^(.{2,60}?(?:长|任|员|记|席|师))([\u4e00-\u9fa5]{2,3})$', seg)
        if not m:
            continue
        title, name = m.group(1).strip(), m.group(2)
        title = re.sub(r'[、，,；;：:\s]+$', '', title)
        if not re.search(r'(厅|局|委|办|部|院|中心|政府|党委|党组|处|科|室|校|所)', title):
            continue
        if name not in [o['name'] for o in out]:
            out.append({'name': name, 'title': title})
    return out


def parse_zhengzhou(html, url):
    """郑州市政府新闻发布会：发布人/主持人分块，正文以「职务 姓名」行分隔发言。"""
    lines = html_to_lines(html)
    title = ''
    m = re.search(r'<title[^>]*>(.*?)</title>', html, re.S)
    if m:
        title = re.sub(r'\s*-\s*新闻发布稿\s*$', '', unescape(m.group(1))).strip()
    date = ''
    si = None
    for i, ln in enumerate(lines):
        if re.match(r'^时间[：:]', ln):
            date = norm_date(ln)
            si = i
            break
    if not date:
        for ln in lines:
            if re.search(r'时间[：:]\s*20\d{2}', ln):
                date = norm_date(ln)
                break
    # 发布人块：每行「姓名 职务」，以首个空格为界（姓名内部没有空格）；
    # 页面常在职务中间折行，故职务未以职务名结尾时并上下一行。
    attendees, seen = [], set()
    started = False
    for idx, ln in enumerate(lines):
        if re.match(r'^发布人[：:]', ln):
            started = True
            continue
        if started:
            if re.match(r'^(主持人|时间)[：:]', ln):
                break
            t = ln.strip()
            if not t:
                continue
            parts = t.split(' ')
            name, ttl = '', ''
            if 2 <= len(parts[0]) <= 4 and len(parts) > 1:
                name = parts[0]
                ttl = _nows(''.join(parts[1:]))
            else:
                name, ttl = _split_name_title(t)
            if name and ttl:
                j = idx + 1
                while (not re.search(r'(?:长|任|员|记|席|师)$', ttl)) and j < len(lines) \
                        and lines[j].strip() and not re.match(r'^(主持人|时间|发布人)[：:]', lines[j]):
                    ttl += _nows(lines[j])
                    j += 1
            if name and ttl and name not in seen:
                seen.add(name)
                attendees.append({'name': name, 'title': ttl})
    host = ''
    for i, ln in enumerate(lines):
        mm = re.match(r'^主持人[：:]\s*(.*)$', ln)
        if mm:
            rest = mm.group(1).strip()
            if not rest:
                for j in range(i + 1, min(i + 4, len(lines))):
                    if lines[j].strip():
                        rest = lines[j]
                        break
            name, ttl = _name_title_loose(rest)
            if name:
                host = '%s（%s）' % (name, ttl) if ttl else name
                attendees = [a for a in attendees if a['name'] != name]
                seen.add(name)
            break
    # 正文：会议「时间：」行之后的首个非空行（主持人发言标签）
    if si is None:
        return None
    for j in range(si + 1, min(si + 5, len(lines))):
        if lines[j]:
            si = j
            break
    body = trim_tail(lines_to_text(lines[si:]))
    return {'title': title, 'date': date, 'place': '', 'host': host,
            'attendees': attendees, 'transcript': body, 'published': date,
            'issuer': '郑州市人民政府新闻办公室', 'page_text': lines_to_text(lines)}


ADAPTERS = {
    'wsjkw.hebei.gov.cn': parse_hebei_wjs,
    'www.hebei.gov.cn': parse_hebei_gov,
    'www.qhio.gov.cn': parse_qhio,
    'www.jiangsu.gov.cn': parse_jiangsu,
    'www.zhengzhou.gov.cn': parse_zhengzhou,
}


def parse_page(html, url):
    host = urllib.parse.urlparse(url).netloc
    fn = ADAPTERS.get(host)
    if not fn:
        return None
    return fn(html, url)


# --------------------------------------------------------------------------
# 候选发现（列表页）
# --------------------------------------------------------------------------
LIST_SOURCES = [
    # (站点标签, 列表 URL 模板, 页后缀, 文章 URL 正则)
    # 说明：青海省新闻办（www.qhio.gov.cn）页面为 GB2312 编码，与「按 UTF-8 解码再比对」的
    # 复核管线不兼容（主代理实测 23/30，差的 7 条正是该站），本轮已整体移出候选池，
    # 解析适配器 parse_qhio 保留以便后续单独建 GB2312 子集。
    ('河北卫健委', 'https://wsjkw.hebei.gov.cn/xwfb/index%s.jhtml',
     ['', '_1', '_2', '_3', '_4', '_5', '_6', '_7', '_8'],
     r'https?://wsjkw\.hebei\.gov\.cn/xwfb/\d{6}\.jhtml'),
    ('江苏省政府', 'http://www.jiangsu.gov.cn/col/col47209/index.html', [''],
     r'http://www\.jiangsu\.gov\.cn/art/20\d{2}/\d+/\d+/art_\d+_\d+\.html'),
    ('河北省政府新闻办',
     'https://www.hebei.gov.cn/columns/6b529089-3c22-40ef-8d24-fda72cb33bf5/index.html', [''],
     r'https://www\.hebei\.gov\.cn/columns/6b529089-3c22-40ef-8d24-fda72cb33bf5/20\d{4}/\d+/[\w-]+\.html'),
    ('郑州市政府新闻办', 'https://www.zhengzhou.gov.cn/conference/index.jhtml',
     ['', '_1', '_2'], r'https://www\.zhengzhou\.gov\.cn/conference3/\d+\.jhtml'),
]

EXCLUDE_URL_PAT = re.compile(r'/(301|522|jgzz|zfxxgkzn)\.jhtml$')
TITLE_KEEP = re.compile(r'(发布会|实录|答问|记者会|吹风会)')


def discover():
    """返回 [(label, url, title_hint)]，按站点分组。"""
    found = []
    for label, tpl, suffixes, urlpat in LIST_SOURCES:
        got = []
        for sfx in suffixes:
            u = tpl % sfx if '%s' in tpl else tpl
            html, st = fetch(u)
            if st != 200:
                print('  [list fail] %s %s' % (u, st))
                continue
            for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
                href = urllib.parse.urljoin(u, m.group(1).strip())
                txt = re.sub(r'<[^>]+>', '', m.group(2))
                txt = re.sub(r'\s+', ' ', unescape(txt)).strip()
                if not re.match(urlpat, href):
                    continue
                if EXCLUDE_URL_PAT.search(href):
                    continue
                if href in [g[1] for g in got]:
                    continue
                got.append((label, href, txt))
        print('  %s: %d 条候选' % (label, len(got)))
        found.extend(got)
    return found


# --------------------------------------------------------------------------
# 校验与成集
# --------------------------------------------------------------------------
def char_len(s):
    return len(re.sub(r'\s+', '', s or ''))


def normalize_sample(raw, url):
    """字段清理 + transcript 截断到 8000 字以内（仅按行尾截断，不改写）。"""
    tr = raw.get('transcript') or ''
    truncated = False
    if char_len(tr) > 8000:
        keep = []
        total = 0
        for ln in tr.split('\n'):
            n = char_len(ln)
            if total + n > 8000:
                break
            keep.append(ln)
            total += n
        tr = '\n'.join(keep).rstrip()
        truncated = True
    return tr, truncated


def quality_check(raw, url):
    """返回 (ok, reasons, info)。硬规则来自合同。"""
    reasons = []
    pt = raw.get('page_text') or ''
    tr = raw.get('transcript') or ''
    n = char_len(tr)
    if not raw.get('title'):
        reasons.append('缺 title')
    if not raw.get('date') or not re.match(r'^\d{4}-\d{2}-\d{2}$', raw.get('date') or ''):
        reasons.append('日期无效')
    atts = raw.get('attendees') or []
    if not atts:
        reasons.append('attendees 为空')
    if n < 400:
        reasons.append('transcript 过短(%d)' % n)
    if n > 8000:
        reasons.append('transcript 过长(%d)' % n)
    marks = (len(re.findall(r'[：:]\s*$', tr, re.M))
             + len(re.findall(r'【[^】]{2,10}】', tr))
             + len(re.findall(r'^[\u4e00-\u9fa5A-Za-z]{2,4}（[^）]{2,40}）\s*[：:]', tr, re.M)))
    if marks < 3:
        reasons.append('缺少发言人标记(%d)' % marks)
    # 姓名可溯
    flat_pt = flat(pt)
    for a in atts:
        if flat(a.get('name', '')) not in flat_pt:
            reasons.append('姓名不在正文:%s' % a.get('name'))
    # 职务必须完整（以职务名收尾），防止页面折行导致的截断职务
    for a in atts:
        t = a.get('title', '')
        if len(t) < 4 or not re.search(r'(长|任|员|记|席|师|生|管|监|事|编|辑|者|家|官|校|董|计)$', t):
            reasons.append('职务疑似截断:%s/%s' % (a.get('name'), t))
        # 一条嘉宾记录里不应出现第二个职务（页面折行被误并）
        if len(re.findall(r'(?:处|局|厅|科|室|办|部|委)(?:长|主任)', t)) >= 2:
            reasons.append('职务疑似拼接:%s/%s' % (a.get('name'), t))
    # 逐字可溯
    if flat(tr) not in flat_pt:
        reasons.append('transcript 非正文子串')
    # 决议红线：发布会不得出现「会议确定/原则同意」式议定事项
    if re.search(r'(会议确定|会议原则同意|会议决定|议定事项)', tr):
        reasons.append('正文含议定事项表述')
    ok = not reasons
    return ok, reasons, {'len': n, 'marks': marks, 'att': len(atts)}


QUERY = ('把下列新闻发布会的文字实录整理成会议纪要，输出结构化 JSON：'
         'topics / decisions / action_items。本次为信息发布类会议，官方未形成议定事项，'
         'decisions 与 action_items 必须为空数组，不得编造。')


def difficulty_of(n, att=0):
    """难度按「实录长度 + 具名发言人数」综合判定（确定性规则，报告里披露）。"""
    if n >= 7600 and att >= 5:
        return 'hard'
    if n >= 7000 or att >= 4:
        return 'medium'
    return 'easy'


def make_sample(idx, label, url, raw, truncated):
    n = char_len(raw['transcript'])
    host = raw.get('host') or ''
    return {
        'id': 's3a-%04d' % idx,
        'scenario': 'minutes',
        'sub_scenario': '发布会实录',
        'meeting_type': 'press_conference',
        'difficulty': difficulty_of(n, len(raw['attendees'])),
        'input': {
            'meeting_title': raw['title'],
            'meeting_time': raw['date'],
            'meeting_place': raw.get('place') or '',
            'host': host,
            'attendees': [{'name': a['name'], 'title': a.get('title', '')} for a in raw['attendees']],
            'observers': [],
            'transcript': raw['transcript'],
        },
        'query': QUERY,
        'expected': {
            'has_decisions': False,
            'decisions': [],
            'action_items': [],
            'gold_source': 'none',
            'gold_note': '信息发布类会议，官方未发布议定事项',
        },
        'real_level': 'L0',
        'provenance': {
            'source_type': '政府新闻发布会文字实录',
            'url': url,
            'issuing_org': raw.get('issuer') or label,
            'published': raw.get('published') or raw['date'],
            'fetched_at': datetime.date.today().isoformat(),
            'transcript_basis': 'verbatim',
            'transcript_truncated': bool(truncated),
        },
        'split': 'dev' if idx % 3 == 0 else 'test',
    }


PER_SITE_CAP = {'河北卫健委': 17, '江苏省政府': 6, '郑州市政府新闻办': 7,
                '青海省新闻办': 0, '河北省政府新闻办': 0}
SITE_ORDER = ['河北卫健委', '江苏省政府', '郑州市政府新闻办', '青海省新闻办', '河北省政府新闻办']
TARGET = 30


def build(limit=TARGET, verbose=True):
    """采集 -> 解析 -> 校验 -> 按站点配额挑选（同站点优先原文本就 ≤8000 字的）。"""
    cands = discover()
    ok_pool, rejected = [], []
    seen_url = set()
    for label, url, hint in cands:
        if url in seen_url:
            continue
        seen_url.add(url)
        html, st = fetch(url)
        if st != 200:
            rejected.append((url, 'HTTP %s' % st))
            continue
        raw = parse_page(html, url)
        if not raw:
            rejected.append((url, '解析失败/非实录页面'))
            continue
        orig_len = char_len(raw['transcript'])
        tr, truncated = normalize_sample(raw, url)
        raw['transcript'] = tr
        ok, reasons, info = quality_check(raw, url)
        if verbose:
            print('  [%s] %s orig=%d att=%d host=%s %s' % (
                'OK ' if ok else 'REJ', url[-40:], orig_len, info['att'],
                (raw.get('host') or '-')[:10], ','.join(reasons)))
        if not ok:
            rejected.append((url, '; '.join(reasons)))
            continue
        ok_pool.append({'label': label, 'url': url, 'raw': raw, 'truncated': truncated,
                        'orig_len': orig_len, 'info': info})

    # 每个站点内：未截断优先 -> 有主持人优先 -> 原始长度短的优先
    picked = []
    for label in SITE_ORDER:
        rows = [r for r in ok_pool if r['label'] == label]
        rows.sort(key=lambda r: (not bool(r['raw'].get('host')), r['truncated'], r['orig_len']))
        picked.extend(rows[:PER_SITE_CAP.get(label, 0)])
    picked = picked[:limit]
    samples = []
    audit = []
    for i, r in enumerate(picked, start=1):
        samples.append(make_sample(i, r['label'], r['url'], r['raw'], r['truncated']))
        audit.append({'id': 's3a-%04d' % i, 'site': r['label'], 'url': r['url'],
                      'orig_len': r['orig_len'], 'final_len': r['info']['len'],
                      'truncated': r['truncated'], 'attendees': r['info']['att'],
                      'has_place': bool(r['raw'].get('place')),
                      'has_host': bool(r['raw'].get('host')),
                      'reasons_ok': True})
    return samples, rejected, audit


def write_jsonl(samples, path=OUT_JSONL):
    with open(path, 'w', encoding='utf-8') as f:
        for s in samples:
            f.write(json.dumps(s, ensure_ascii=False) + '\n')
    print('写入 %s：%d 条' % (path, len(samples)))


def verify(path=OUT_JSONL, live=True, dump=True):
    """严格校验（逐条实时重抓）：字段完整率 / 姓名可溯 / transcript 逐字可溯 / URL 200。

    严格口径：
      - 必须 HTTP 200 且拿到完整文档（含 </html>），否则记 fail（站点偶发半包不放过）；
      - 页面按 site 声明的编码解码（本批全部 UTF-8），去标签、去空白后作为比对底本；
      - transcript 去空白后必须是该底本的子串；同时输出页面字数与 transcript 字数，便于交叉核对。
    """
    rows = [json.loads(l) for l in open(path, encoding='utf-8')]
    n = len(rows)
    stat = {'title': 0, 'time': 0, 'attendees': 0, 'transcript': 0,
            'name_trace': 0, 'name_total': 0, 'tr_trace': 0, 'url200': 0,
            'place': 0, 'host': 0, 'utf8_strict': 0, 'complete_doc': 0}
    detail, bad = [], []
    for row in rows:
        inp = row['input']
        for k, key in (('title', 'meeting_title'), ('time', 'meeting_time'),
                       ('attendees', 'attendees'), ('transcript', 'transcript')):
            if inp.get(key):
                stat[k] += 1
        if inp.get('meeting_place'):
            stat['place'] += 1
        if inp.get('host'):
            stat['host'] += 1
        html, st = fetch(row['provenance']['url'], use_cache=False)
        pt = ''
        utf8_ok = False
        raw = _RAW.get(row['provenance']['url']) or b''
        if raw:
            try:
                raw.decode('utf-8')
                utf8_ok = True
                stat['utf8_strict'] += 1
            except UnicodeDecodeError:
                utf8_ok = False
        if st == 200:
            stat['url200'] += 1
            if re.search(r'(?i)</html\s*>', html):
                stat['complete_doc'] += 1
            pt = flat(lines_to_text(html_to_lines(html)))
        ok_name = True
        for a in inp['attendees']:
            stat['name_total'] += 1
            if flat(a['name']) in pt:
                stat['name_trace'] += 1
            else:
                ok_name = False
        tr_ok = bool(pt) and flat(inp['transcript']) in pt
        if tr_ok:
            stat['tr_trace'] += 1
        else:
            bad.append(row['id'])
        detail.append({'id': row['id'], 'url': row['provenance']['url'], 'http': st,
                       'page_chars': len(pt), 'transcript_chars': char_len(inp['transcript']),
                       'substring_ok': tr_ok, 'names_all_found': ok_name,
                       'utf8_strict_ok': utf8_ok,
                       'truncated': row['provenance'].get('transcript_truncated', False)})
    print(json.dumps({'n': n, 'stat': stat, 'bad_trace': bad}, ensure_ascii=False, indent=2))
    if dump:
        with open(os.path.join(ROOT, '_cache', 's3a_verify.json'), 'w', encoding='utf-8') as f:
            json.dump(detail, f, ensure_ascii=False, indent=1)
        print('逐条校验证据 -> _cache/s3a_verify.json')
    return stat


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--probe', action='store_true')
    ap.add_argument('--build', action='store_true')
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--limit', type=int, default=TARGET)
    a = ap.parse_args()
    if a.probe:
        cands = discover()
        for label, url, hint in cands:
            html, st = fetch(url)
            if st != 200:
                print('[%s] %s -> HTTP %s' % (label, url, st)); continue
            raw = parse_page(html, url)
            if not raw:
                print('[%s] %s -> 解析失败' % (label, url)); continue
            tr, _ = normalize_sample(raw, url)
            raw['transcript'] = tr
            ok, reasons, info = quality_check(raw, url)
            print('[%s] %s\n    ok=%s len=%d att=%d host=%r place=%r date=%s\n    reasons=%s\n    att=%s' % (
                label, url, ok, info['len'], info['att'], raw.get('host'),
                raw.get('place'), raw.get('date'), reasons,
                [(x['name'], x['title'][:16]) for x in raw['attendees']]))
    if a.build:
        samples, rejected, audit = build(limit=a.limit)
        write_jsonl(samples)
        per = {}
        for x in audit:
            per[x['site']] = per.get(x['site'], 0) + 1
        print('站点分布:', per)
        print('截断:', sum(1 for x in audit if x['truncated']), '/', len(audit))
        print('被拒:', len(rejected))
        with open(os.path.join(ROOT, '_cache', 's3a_rejected.json'), 'w', encoding='utf-8') as f:
            json.dump(rejected, f, ensure_ascii=False, indent=1)
        with open(os.path.join(ROOT, '_cache', 's3a_audit.json'), 'w', encoding='utf-8') as f:
            json.dump(audit, f, ensure_ascii=False, indent=1)
    if a.verify:
        verify()


if __name__ == '__main__':
    main()
