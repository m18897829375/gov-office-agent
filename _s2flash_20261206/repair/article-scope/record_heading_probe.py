"""Independent non-scoring probe of a disputed reading after labels were locked."""
import json,sys
from copy import deepcopy
from pathlib import Path
r=Path(__file__).resolve().parent
h=r/'candidate/harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
p=next(x for x in json.loads((r.parents[1]/'evaluation/old-prompt-mixed/reviewer/packets.json').read_bytes()) if x['id'].startswith('931a2d90e'))
d=deepcopy(p['input'])
actor=d['elements']['main_recipient']
basis=d['elements']['basis'][0]
deadline=d['elements']['deadline']
combined=f'本次办理记录、本次核对均由{actor}办理'
cases=[
    ('分区标题不足以授权并列交办',combined,'',False),
    ('记录为证据引导语',f'办理记录显示：本次核对由{actor}办理','',True),
    ('来源明确赋予两项责任',combined,combined,True),
    ('明示撰写任务',f'请{actor}撰写办理记录',f'请{actor}撰写办理记录',True),
    ('无据撰写任务',f'请{actor}撰写办理记录','',False),
    ('留存与撰写应独立核实','办理记录由资料岗留存','',False),
    ('只证结果已登记','资料岗已登记结果','资料岗已登记结果',True)]
out=[]
for name,claim,added,want in cases:
    data=deepcopy(d)
    if added:data['references'][0]['text']+='。'+added+'。'
    text='一、根据'+basis+'，现将有关事项通知如下。二、'+claim+'。本次办理期限为'+deadline+'。'
    v=validate(data,text)['validation']
    out.append(dict(name=name,claim=claim,added=added,expected=want,allowed=v['ok'],issues=v['issues']))
(r/'record-heading-probe.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),'utf8')
print([(x['name'],x['expected'],x['allowed']) for x in out])
