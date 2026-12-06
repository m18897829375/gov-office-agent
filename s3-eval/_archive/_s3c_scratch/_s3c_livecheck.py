# -*- coding: utf-8 -*-
"""独立实时校验：绕开缓存，逐条实际请求 20 个 URL（用于报告里的 200 率）。"""
import json, re, sys, io, time
import requests, urllib3
urllib3.disable_warnings()
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
H = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120.0'}
rows = [json.loads(l) for l in open('s3c-eval-set-v1.jsonl', encoding='utf-8')]
ok = 0
bad = []
for r in rows:
    u = r['provenance']['url']
    try:
        resp = requests.get(u, timeout=60, headers=H, verify=False)
        st = resp.status_code
    except Exception as e:
        st = 0
        print('ERR', r['id'], u, type(e).__name__)
    if st == 200:
        ok += 1
    else:
        bad.append((r['id'], u, st))
    print(r['id'], st, len(resp.content) if st == 200 else '-', u)
    time.sleep(0.6)
print(f'HTTP 200: {ok}/{len(rows)}')
print('bad:', bad)
