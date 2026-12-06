# -*- coding: utf-8 -*-
import requests, re, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}
r = requests.get('http://www.xnrd.gov.cn/info/1267/3075.htm', timeout=40, headers=H)
t = r.content.decode('utf-8', 'ignore')
print('--- links containing info/1267 or list ---')
for m in sorted(set(re.findall(r'href="([^"]+)"', t))):
    if '1267' in m or 'list' in m.lower() or 'gongbao' in m.lower():
        print(m)
