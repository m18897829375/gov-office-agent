import time
from cell import root,now,save
from matrix import rows
from isolated import isolated
from confirmation import transition
import extended
plan=[('a',12,0),('a',14,0),('b',14,.75),('b',12,.75)]
save(root/'peak-paired-protocol.json',dict(frozen_at=now(),schedule=plan,load=20,pace_ms=100,primary='all-client p50,p95,visible/20,full journal integrity,usable drafts per hour',note='independent confirmation after original 57-cell selection, same sequence in each pair; engine shared prefix retained'))
while not (root/'cachev2.out').exists() or 'CACHE_V2_COMPLETE' not in (root/'cachev2.out').read_text('utf8',errors='replace'):
    time.sleep(4)
original=extended.selected
for key,cap,spread in plan:
    pointer=root/f'paired-source-{key}.txt'
    while not pointer.exists():time.sleep(4)
    name=pointer.read_text('utf-8-sig').strip()
    samples=rows(name)
    assert len({s['case_id'] for s in samples})==len(samples)==20
    extended.selected=lambda n,split,offset:samples
    isolated('peak-pair-'+key,20,('fixed',cap,100),split=name,spread=spread)
extended.selected=original
transition(('fixed',12,100))
print('PEAK_PAIR_COMPLETE',now(),flush=True)
