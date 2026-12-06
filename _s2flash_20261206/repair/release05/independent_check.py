import json,hashlib
from pathlib import Path
r=Path(__file__).resolve().parent
project=r.parents[1]
from test_delivery import validate,packet,cases
study=project/'evaluation/old37-expression'
data=json.loads((study/'input.json').read_bytes())
checks=[]
for entry in json.loads((study/'cases.json').read_bytes()):
    assert hashlib.sha256(entry['body'].encode()).hexdigest()==entry['sha256']
    v=validate(data,entry['body'],False)['validation']
    checks.append(dict(id=entry['id'],want=entry['expected_allowed'],allowed=v['ok'],issues=v['issues']))
(r/'independent-check.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2),'utf8')
print('paired discrepancies',[(x['id'],x['issues']) for x in checks if x['want']!=x['allowed']])
