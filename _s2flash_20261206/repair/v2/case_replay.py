import json,sys
from pathlib import Path
r=Path(__file__).resolve().parent
h=(r.parent if sys.argv[1]=='v1' else r)/'candidate/harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_records import cases,packet,validate
rows=[]
for name,title,source,claim,want in cases:
    data,body=packet(title,source,claim)
    v=validate(data,body)['validation']
    rows.append(dict(case=name,expected=want,allowed=v['ok'],issues=v['issues']))
(r/(sys.argv[1]+'-record-replay.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),'utf8')
print(sys.argv[1],sum(x['expected']==x['allowed'] for x in rows),len(rows),[(x['case'],x['allowed']) for x in rows if x['expected']!=x['allowed']])
