import json,sys,hashlib
from collections import Counter
from pathlib import Path
out=Path(__file__).resolve().parent
g=out.parent
root=g.parents[1]
review=g.parent/'review'
version=sys.argv[1]
h={'D-debug4':root/'_s2repair_20261205/entryfix-20261206/D-debug4','candidate2':g/'candidate2','candidate3':out/'candidate3'}[version]/'harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
packets={r['id']:r for f in review.glob('live-*-blind/packets.json') for r in json.loads(f.read_bytes())}
rows=[]
for r in json.loads((review/'field-quality.json').read_bytes())['rows']:
    p=packets[r['blind_id']]
    if not p['draft']: continue
    validation=validate(p['material'],p['draft'],False)['validation']
    rows.append(dict(id=p['id'],path=r['path'],case=r['case'],wave=r['wave'],revision=r['revision'],decision=r['decision'],reason=r['reason'],live_ready=r['ready'],live_issues=r['validation_issues'],allowed=validation['ok'],issues=validation['issues'],sha256=hashlib.sha256(p['draft'].encode()).hexdigest()))
assert len(rows)==47
(out/(version+'-47.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
print(version,Counter((r['decision'],r['allowed']) for r in rows))
