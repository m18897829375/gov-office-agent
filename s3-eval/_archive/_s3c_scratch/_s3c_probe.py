# -*- coding: utf-8 -*-
"""S3c 侦察：验证候选源可达性 + 结构"""
import requests, re, sys, io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}

urls = [
    'http://www.xnrd.gov.cn/info/1267/3075.htm',
    'http://www.dcrd.gov.cn/resources//uploads/20250623/1750670060740036244.pdf',
    'https://file.henanrd.gov.cn/cms/file/20260922/31d9d9f4e3dc431f8cc84d1a59f1fe73.pdf',
    'https://xnrdw.gov.cn/upload/files/2020/7/24/241202829.pdf',
]
for u in urls:
    try:
        r = requests.get(u, timeout=40, headers=H, verify=False)
        print(u, '->', r.status_code, r.headers.get('content-type'), len(r.content))
    except Exception as e:
        print(u, '-> ERR', type(e).__name__, str(e)[:200])
