# -*- coding: utf-8 -*-
import requests, re, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
import urllib3; urllib3.disable_warnings()
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}
def get(u):
    r = requests.get(u, timeout=40, headers=H, verify=False)
    try: t = r.content.decode('utf-8')
    except Exception: t = r.content.decode('gbk','ignore')
    return r.status_code, t
for u in ['http://www.xnrd.gov.cn/zlzx/cwhgb.htm',
          'http://www.xnrd.gov.cn/zlzx/zrhyjy.htm',
          'http://www.xnrd.gov.cn/cwhhy.htm',
          'http://www.rd.yuexiu.gov.cn/yxrd/cwhhy/index.shtml',
          'http://www.dcrd.gov.cn/htmls/changweihuigongbaojulei/list-1.html',
          'http://www.yqrd.gov.cn/cwhy/hyjy/']:
    try:
        sc, t = get(u)
        print('=====', u, sc, len(t))
        for m in re.findall(r'(?is)<a[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', t)[:40]:
            txt = re.sub(r'<[^>]+>', '', m[1]).strip()
            if txt and ('纪要' in txt or '公报' in txt or '会议' in txt):
                print('  ', m[0][:100], '|', txt[:60])
    except Exception as e:
        print('=====', u, 'ERR', type(e).__name__, str(e)[:150])
