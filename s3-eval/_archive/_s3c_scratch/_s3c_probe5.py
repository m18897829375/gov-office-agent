# -*- coding: utf-8 -*-
import requests, re, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}
lists = [
 'https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/8jrd/',
 'https://www.szft.gov.cn/bmxx_qt/qrd/rdhy/cwhhy/',
 'http://www.rd.yuexiu.gov.cn/',
 'http://www.dcrd.gov.cn/',
 'http://www.xnrd.gov.cn/',
 'http://www.yqrd.gov.cn/cwhy/hyjy/',
 'http://www.njgcrd.gov.cn/',
 'http://glrd.njgl.gov.cn/',
]
for u in lists:
    try:
        r = requests.get(u, timeout=40, headers=H, verify=False)
        t = r.content
        enc = 'utf-8'
        try:
            t = t.decode('utf-8')
        except Exception:
            t = t.decode('gbk', 'ignore'); enc = 'gbk'
        print('=====', u, r.status_code, enc, len(t))
        hrefs = re.findall(r'href="([^"]+)"', t)
        keep = [h for h in hrefs if re.search(r'(hyjy|jiyao|cwhhy|gongbao|gb|info/|post_|art_|\.pdf)', h, re.I)]
        print(len(hrefs), 'hrefs;', len(keep), 'cand')
        for h in keep[:25]:
            print('   ', h[:120])
    except Exception as e:
        print('=====', u, 'ERR', type(e).__name__, str(e)[:120])
