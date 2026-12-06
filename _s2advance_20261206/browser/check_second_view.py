"""Recheck frozen source snapshot, HTTP access log and full-denominator comparisons."""
from collections import Counter
import re
from run import HERE,read,save
from replay_provider import fingerprint
from timing import iso

root=HERE/'second-view'
report=[]
for n in (5,20):
    wave=HERE.parent/'field/live'/('2-candidate-5' if n==5 else '3-candidate-20')
    f=root/f'completed-waves-{n}'
    proof=read(f/'summary.json')
    archived=read(f/'snapshot-sha256.json')
    assert all(fingerprint(wave/'runtime'/rel)==h==fingerprint(f/'snapshot'/rel) for rel,h in archived.items())
    clock=read(f/'clock.json')
    assert clock['start_unix']>=clock['field_complete']['at']
    assert not (f/'unexpected-model-traffic.jsonl').exists()
    accesses={}
    for variant in ('baseline','candidate2'):
        records=re.findall(r'"([A-Z]+) [^"]+ HTTP/[0-9.]+"', (f/variant/'server.log').read_text('utf8'))
        assert records and set(records)<={'GET','HEAD','OPTIONS'}
        accesses[variant]=dict(Counter(records))
    for width in (1280,1440):
        old=proof[f'baseline-{width}']
        new=proof[f'candidate2-{width}']
        assert old['denominator']==new['denominator']==n
        assert [(r['case'],r.get('digest'),r.get('session'),r.get('state')) for r in old['cases']]==[(r['case'],r.get('digest'),r.get('session'),r.get('state')) for r in new['cases']]
        for r in new['cases']:
            if r['same_revision'] is not None:
                px=read(f/'candidate2'/str(width)/r['case']/'text-pixels.json')
                assert px['visible'] and px['fullRangeInViewport'] and px['stable_changed_pixels']>=24 and px['windowScroll']==0
                if r['basis_expected']:assert r['basis_visible'] and r['editor']
        report.append(dict(load=n,viewport=[width,720 if width==1280 else 900],original_http=old['http_original'],
                           verified_saved=new['seen'],old_visible=old['body_visible'],new_visible=new['body_visible'],
                           expected_basis=new['basis_expected'],old_body_editor_basis=old['both'],new_body_editor_basis=new['both'],
                           no_model_calls=True,http_methods=accesses,start=iso(clock['start_unix']),end=iso(clock['end_unix'])))
save(root/'checked.json',report)
print(report)
