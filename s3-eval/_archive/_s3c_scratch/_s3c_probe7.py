# -*- coding: utf-8 -*-
import requests, re, sys, io, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
import urllib3; urllib3.disable_warnings()
from pypdf import PdfReader
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}
def html_text(u):
    r = requests.get(u, timeout=60, headers=H, verify=False)
    try: t = r.content.decode('utf-8')
    except Exception: t = r.content.decode('gbk','ignore')
    t = re.sub(r'(?is)<(script|style).*?</\1>', '', t)
    t = re.sub(r'(?is)<br\s*/?>', '\n', t)
    t = re.sub(r'(?is)</(p|div|tr|h\d|li|td)>', '\n', t)
    t = re.sub(r'(?s)<[^>]+>', '', t)
    t = t.replace('\xa0',' ').replace('&nbsp;',' ')
    return [l.strip() for l in t.splitlines() if l.strip()]
u = 'http://www.yqrd.gov.cn/cwhy/hyjy/202411/t20241127_1984996.html'
print('===== YQ', u)
print('\n'.join(html_text(u)))
u2 = 'http://www.rd.yuexiu.gov.cn/data/cms/category/cwhhy/rendb1763965529966828.pdf'
os.makedirs('_cache/s3c', exist_ok=True)
p = '_cache/s3c/yx55.pdf'
if not os.path.exists(p):
    r = requests.get(u2, timeout=90, headers=H, verify=False); open(p,'wb').write(r.content)
print('===== YX', u2)
txt = '\n'.join((pg.extract_text() or '') for pg in PdfReader(p).pages)
print(txt.replace('\u3000',' ')[:4000])
