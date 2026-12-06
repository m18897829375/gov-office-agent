import json,time
import extended
from isolated import isolated
from cell import root,now
from matrix import rows
while not (root/'appendix12.out').exists() or 'APPENDIX12_COMPLETE' not in (root/'appendix12.out').read_text('utf8',errors='replace'):
    time.sleep(4)
for n in [5,20]:
    pointer=root/f'cache-v2-name-{n}.txt'
    while not pointer.exists():time.sleep(3)
    name=pointer.read_text('utf-8-sig').strip()
    material=rows(name)
    assert len(material)==n
    extended.selected=lambda count,split,rotation:material
    conf=tuple(json.loads((root/f'cache-choice-{n}.json').read_text('utf-8-sig')))
    for mode in ['unseen','replay']:
        isolated('cache-v2-'+mode,n,conf,name)
print('CACHE_V2_COMPLETE',now(),flush=True)
