# -*- coding: utf-8 -*-
import requests, re, sys, io, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
import urllib3; urllib3.disable_warnings()
from pypdf import PdfReader
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36'}
os.makedirs('_cache/s3c', exist_ok=True)

def pdftext(u, key):
    p = '_cache/s3c/%s.pdf' % key
    if not os.path.exists(p):
        r = requests.get(u, timeout=120, headers=H, verify=False)
        open(p, 'wb').write(r.content)
        print('  dl', key, len(r.content))
    return '\n'.join((pg.extract_text() or '') for pg in PdfReader(p).pages)

print('##### AY attendee list')
t = pdftext('https://file.henanrd.gov.cn/cms/file/20260922/31d9d9f4e3dc431f8cc84d1a59f1fe73.pdf', 'ay')
i = t.find('市十五届人大常委会第二十五次会议出席人员名单', 3000)
print(t[i:i+1800].replace('\u3000', ' '))

print('##### DC list page')
r = requests.get('http://www.dcrd.gov.cn/htmls/changweihuigongbaojulei/list-1.html', timeout=40, headers=H)
t2 = r.content.decode('utf-8', 'ignore')
for h, txt in re.findall(r'(?is)<a[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', t2):
    txt = re.sub(r'<[^>]+>', '', txt).strip()
    if txt:
        print('  ', h[:110], '|', txt[:60])
