import json,hashlib
from pathlib import Path
from collections import Counter
r=Path(__file__).resolve().parent
source=r.parents[1]/'runtime/runs/old-base20/runtime'
p=source/'mcp-links.ndjson'
lines=p.read_bytes().splitlines()
links={}
bad=[]
for i,l in enumerate(lines,1):
    try:
        row=json.loads(l)
        links[row['http_request_id']]=row
    except ValueError:
        bad.append(i)
records=[]
for e in (source/'dsh').glob('*/events.jsonl'):
    rows=[json.loads(l) for l in e.read_bytes().splitlines()]
    calls={w['callId']:w for w in rows if w['type']=='tool_call'}
    for row in rows:
        call=calls.get(row.get('callId'))
        if row['type']!='tool_result' or not call or not call['tool'].endswith(('biz_draft_write','biz_draft_submit','biz_revision_revise')):continue
        if row['status']=='error' and row['result'].startswith('Error: Input validation error:'):
            records.append(dict(session=e.parent.name,call=row['callId'],stage='before_handler',reason=row['result']))
            continue
        receipt=json.loads(row['result'])
        err=receipt.get('error',{})
        req=receipt.get('http_request_id') or err['http_request_id']
        status=receipt.get('http_status') or err['status']
        matched=req in links
        if matched:
            assert links[req]['http_status']==status and (not receipt.get('args_digest') or links[req]['args_digest']==receipt['args_digest'])
        records.append(dict(session=e.parent.name,call=row['callId'],tool=call['tool'],stage='matched' if matched else 'http_receipt_missing_link',http_status=status,request_id=req))
result=dict(source_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),bad_lines=bad,counts=dict(Counter(z['stage'] for z in records)),records=records)
(r/'historical-join.json').write_text(json.dumps(result,indent=2),'utf8')
print(result['counts'])


