# -*- coding: utf-8 -*-
"""临时：抓候选页并导出正文供人工核对（不进交付）"""
import os, re, sys, io, subprocess, time
import requests
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
import urllib3; urllib3.disable_warnings()
from pypdf import PdfReader

H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}
BASE = '_cache/s3c'
os.makedirs(BASE, exist_ok=True)
os.makedirs('_cache/s3c/txt', exist_ok=True)

CANDS = {
 'ft-39': 'https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/8jrd/content/post_12931873.html',
 'ft-43': 'https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/8jrd/content/post_12931903.html',
 'ft-42': 'https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/8jrd/content/post_12931901.html',
 'ft-41': 'https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/8jrd/content/post_12931897.html',
 'ft-40': 'https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/8jrd/content/post_12931889.html',
 'xn-22': 'http://www.xnrd.gov.cn/info/1267/3075.htm',
 'xn-15-2': 'http://www.xnrd.gov.cn/info/1136/1914.htm',
 'xn-15-29': 'http://www.xnrd.gov.cn/info/1149/2049.htm',
 'xn-15-11': 'http://www.xnrd.gov.cn/info/1132/1833.htm',
 'yq-5': 'http://www.yqrd.gov.cn/cwhy/hyjy/202411/t20241127_1984996.html',
 'yq-9': 'http://www.yqrd.gov.cn/cwhy/hyjy/202411/t20241127_1985003.html',
 'yq-8': 'http://www.yqrd.gov.cn/cwhy/hyjy/202411/t20241127_1985001.html',
 'yq-7': 'http://www.yqrd.gov.cn/cwhy/hyjy/202411/t20241127_1984998.html',
 'yq-6': 'http://www.yqrd.gov.cn/cwhy/hyjy/202411/t20241127_1984997.html',
 'yq-4': 'http://www.yqrd.gov.cn/cwhy/hyjy/202411/t20241127_1984995.html',
 'gl-4': 'http://glrd.njgl.gov.cn/art/2017/11/8/art_155_10798.html',
 'dc-26': 'http://www.dcrd.gov.cn/resources//uploads/20250623/1750670060740036244.pdf',
 'dc-36': 'http://www.dcrd.gov.cn/resources//uploads/20261009/1791509273215032747.pdf',
 'yx-55': 'http://www.rd.yuexiu.gov.cn/data/cms/category/cwhhy/rendb1763965529966828.pdf',
 'yx-51': 'http://www.rd.yuexiu.gov.cn/data/cms/category/cwhhy/rendb1751956793739953.pdf',
}

def curl(u, p):
    r = subprocess.run(['curl.exe', '-sS', '-L', '--max-time', '90', '-A', H['User-Agent'], '-o', p, '-w', '%{http_code}', u],
                       capture_output=True, text=True)
    return r.stdout.strip()

def html_text(raw):
    t = raw.decode('utf-8', 'ignore')
    t = re.sub(r'(?is)<(script|style).*?</\1>', '', t)
    t = re.sub(r'(?is)<br\s*/?>', '\n', t)
    t = re.sub(r'(?is)</(p|div|tr|h\d|li|td|span)>', '\n', t)
    t = re.sub(r'(?s)<[^>]+>', '', t)
    t = t.replace('\xa0', ' ').replace('&nbsp;', ' ').replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')
    return [l.strip() for l in t.splitlines() if l.strip()]

for k, u in CANDS.items():
    ext = '.pdf' if u.lower().endswith('.pdf') else '.html'
    p = os.path.join(BASE, k + ext)
    st = None
    if not os.path.exists(p):
        try:
            r = requests.get(u, timeout=90, headers=H, verify=False)
            st = r.status_code
            if st == 200:
                open(p, 'wb').write(r.content)
        except Exception:
            st = curl(u, p)
        time.sleep(0.6)
    if os.path.exists(p):
        if ext == '.pdf':
            try:
                txt = '\n'.join((pg.extract_text() or '') for pg in PdfReader(p).pages)
                txt = re.sub(r'\s+', ' ', txt)
            except Exception as e:
                txt = 'PDFERR ' + str(e)
        else:
            txt = '\n'.join(html_text(open(p, 'rb').read()))
        open(os.path.join(BASE, 'txt', k + '.txt'), 'w', encoding='utf-8').write(txt)
        print(k, st, len(txt))
    else:
        print(k, 'FAIL', st)
