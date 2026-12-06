# -*- coding: utf-8 -*-
"""独立复核 v2：第三方管线 = requests + BeautifulSoup.get_text()（会解析 HTML 实体）。"""
import json, re, time
import requests, urllib3
from bs4 import BeautifulSoup
urllib3.disable_warnings()

rows = [json.loads(l) for l in open('s3a-eval-set-v1.jsonl', encoding='utf-8')]
ok_tr = ok_name = ok_url = 0
fails = []
for r in rows:
    u = r['provenance']['url']
    resp = requests.get(u, timeout=30, verify=False,
                        headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120 Safari/537.36'})
    if resp.status_code == 200:
        ok_url += 1
    soup = BeautifulSoup(resp.content, 'lxml', from_encoding=resp.apparent_encoding or 'utf-8')
    for tg in soup(['script', 'style', 'noscript']):
        tg.decompose()
    page = re.sub(r'\s+', '', soup.get_text())
    tr = re.sub(r'\s+', '', r['input']['transcript'])
    hit = tr in page
    ok_tr += hit
    names_ok = all(re.sub(r'\s+', '', a['name']) in page for a in r['input']['attendees'])
    ok_name += names_ok
    if not (hit and names_ok):
        fails.append((r['id'], 'substr=%s names=%s page=%d tr=%d' % (hit, names_ok, len(page), len(tr))))
    time.sleep(0.3)
print('URL200 %d/%d  transcript %d/%d  names %d/%d' % (ok_url, len(rows), ok_tr, len(rows), ok_name, len(rows)))
print('fails:', fails if fails else 'none')
