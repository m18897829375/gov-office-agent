# -*- coding: utf-8 -*-
import requests, re, sys, io, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}

r = requests.get('http://www.xnrd.gov.cn/info/1267/3075.htm', timeout=40, headers=H)
raw = r.content
for enc in ('utf-8', 'gbk'):
    try:
        t = raw.decode(enc); break
    except Exception as e:
        pass
print('ENC', enc, len(t))
# strip scripts/styles
t2 = re.sub(r'(?is)<(script|style).*?</\1>', '', t)
# find main content
print('--- has meta charset?', re.findall(r'charset=["\']?([\w-]+)', t)[:3])
txt = re.sub(r'(?is)<br\s*/?>', '\n', t2)
txt = re.sub(r'(?is)</(p|div|tr|h\d|li)>', '\n', txt)
txt = re.sub(r'(?s)<[^>]+>', '', txt)
txt = txt.replace('\xa0', ' ').replace('&nbsp;', ' ')
lines = [l.strip() for l in txt.splitlines()]
lines = [l for l in lines if l]
print('LINES', len(lines))
print('\n'.join(lines[:120]))
