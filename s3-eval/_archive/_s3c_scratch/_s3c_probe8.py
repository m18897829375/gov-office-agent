# -*- coding: utf-8 -*-
import requests, re, sys, io, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
import urllib3; urllib3.disable_warnings()
from pypdf import PdfReader
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}

# 1) 福田
for u in ['https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/8jrd/',
          'https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/8jrd/content/post_12931873.html']:
    try:
        r = requests.get(u, timeout=60, headers=H, verify=False)
        print('### FT', u, r.status_code, len(r.content))
    except Exception as e:
        print('### FT ERR', u, type(e).__name__, str(e)[:100])

# 2) 乡宁 公报列表
r = requests.get('http://www.xnrd.gov.cn/zlzx/cwhgb.htm', timeout=40, headers=H)
t = r.content.decode('utf-8', 'ignore')
print('### XN gb list links:')
for h, txt in re.findall(r'(?is)<a[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', t):
    txt = re.sub(r'<[^>]+>', '', txt).strip()
    if 'info/' in h and ('纪要' in txt or '公报' in txt or '会议' in txt):
        print('  ', h, '|', txt[:50])

# 3) 安阳 公报内 会议纪要段
p = '_cache/s3c/ay.pdf'
txt = '\n'.join((pg.extract_text() or '') for pg in PdfReader(p).pages)
i = txt.find('安阳市第十五届人大常委会第二十五次会议纪要')
j = txt.find('安阳市第十五届人大常委会第二十五次会议纪要', i+10)
print('### AY minutes at', i, j)
print(txt[i:i+2500].replace('\u3000',' '))
