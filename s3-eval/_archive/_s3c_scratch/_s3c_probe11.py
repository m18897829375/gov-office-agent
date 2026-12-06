# -*- coding: utf-8 -*-
import sys, io, re
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
for f in ('_cache/s3c/ft_list.html', '_cache/s3c/ft_one.html'):
    t = open(f, encoding='utf-8', errors='ignore').read()
    print('#####', f, len(t))
    for h, txt in re.findall(r'(?is)<a[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', t):
        txt = re.sub(r'<[^>]+>', '', txt).strip()
        if '纪要' in txt or 'post_' in h:
            print('  ', h[:120], '|', txt[:60])
    if f.endswith('one.html'):
        body = re.sub(r'(?is)<(script|style).*?</\1>', '', t)
        body = re.sub(r'(?is)<br\s*/?>', '\n', body)
        body = re.sub(r'(?is)</(p|div|tr|h\d|li|td)>', '\n', body)
        body = re.sub(r'(?s)<[^>]+>', '', body).replace('\xa0', ' ').replace('&nbsp;', ' ')
        lines = [l.strip() for l in body.splitlines() if l.strip()]
        print('---- text lines ----')
        print('\n'.join(lines))
