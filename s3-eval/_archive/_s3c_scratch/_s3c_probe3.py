# -*- coding: utf-8 -*-
import sys, io, os, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
from pypdf import PdfReader
base = r'C:\Users\ASUS\Desktop\agent开发项目\s3-eval\_cache\s3c'
os.makedirs(base, exist_ok=True)
import requests
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}
cands = {
 'dc': 'http://www.dcrd.gov.cn/resources//uploads/20250623/1750670060740036244.pdf',
 'ay': 'https://file.henanrd.gov.cn/cms/file/20260922/31d9d9f4e3dc431f8cc84d1a59f1fe73.pdf',
 'xn': 'https://xnrdw.gov.cn/upload/files/2020/7/24/241202829.pdf',
}
for k, u in cands.items():
    p = os.path.join(base, k + '.pdf')
    if not os.path.exists(p):
        r = requests.get(u, timeout=90, headers=H, verify=False)
        open(p, 'wb').write(r.content)
        print(k, 'downloaded', len(r.content))
    try:
        rd = PdfReader(p)
        txt = '\n'.join((pg.extract_text() or '') for pg in rd.pages)
        print('=====', k, 'pages', len(rd.pages), 'chars', len(txt))
        print(txt[:1500].replace('\u3000', ' '))
    except Exception as e:
        print(k, 'ERR', type(e).__name__, str(e)[:200])
