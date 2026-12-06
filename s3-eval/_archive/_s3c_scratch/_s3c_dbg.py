# -*- coding: utf-8 -*-
import sys, io, re
sys.path.insert(0, '.')
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
import s3c_collect as C

blob = open(C._cache_path('http://www.dcrd.gov.cn/resources//uploads/20250623/1750670060740036244.pdf', '.pdf'), 'rb').read()
spaced = C.pdf_flat(blob)
m = re.search(r"出席：(.*?)缺席：", spaced)
print('ROSTER RAW >>', repr(m.group(1)[:600]))
print()
flat = C.nw(spaced)
i = flat.find('出席：')
print('FLAT >>', flat[i:i+400])
print()
# 福田/安阳 not needed
