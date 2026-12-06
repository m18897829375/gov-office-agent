# -*- coding: utf-8 -*-
import requests, re, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
import urllib3; urllib3.disable_warnings()
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}

def txt(u):
    r = requests.get(u, timeout=40, headers=H, verify=False)
    t = r.content.decode('utf-8', 'ignore')
    t = re.sub(r'(?is)<(script|style).*?</\1>', '', t)
    t = re.sub(r'(?is)<br\s*/?>', '\n', t)
    t = re.sub(r'(?is)</(p|div|tr|h\d|li|td)>', '\n', t)
    t = re.sub(r'(?s)<[^>]+>', '', t)
    t = t.replace('\xa0', ' ').replace('&nbsp;', ' ')
    return [l.strip() for l in t.splitlines() if l.strip()]

for u in ['http://www.yqrd.gov.cn/cwhy/hyjy/202411/t20241127_1985003.html',
          'http://www.yqrd.gov.cn/cwhy/hyjy/202203/t20220301_1306423.html',
          'http://glrd.njgl.gov.cn/art/2017/11/8/art_155_10798.html',
          'https://shyprd.sh.cn/yprd/html/yprd/yprd_qrdcwh/2012-11-05/Detail_1602.htm']:
    print('#####', u)
    try:
        L = txt(u)
        # print lines containing attendance keywords
        for l in L:
            if re.search(r'(出席|列席|应到|实到|请假)', l):
                print('  *', l[:200])
    except Exception as e:
        print('  ERR', type(e).__name__, str(e)[:120])
