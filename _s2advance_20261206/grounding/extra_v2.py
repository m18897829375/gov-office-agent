import json,sys
from copy import deepcopy
from pathlib import Path
out=Path(__file__).resolve().parent
dest=out/'v2-evidence'
variant=sys.argv[1]
h=out/variant/'harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
arch=out.parents[1]/'_s2repair_20261205/field/post-entry/observation-1796531240579379800/D-debug4/diag-04/detail.json'
task=json.loads(arch.read_bytes())['task']
data=json.loads(json.dumps(task['input'],ensure_ascii=False).replace('登记结果','检验记录').replace('演练','北溪').replace('资料岗','质控岗'))
raw=task['head']['output']['model_raw'].replace('登记结果','检验记录').replace('演练','北溪').replace('资料岗','质控岗')
key='请将检验记录及时报送至北溪质控岗'
cases=[
 ('原稿',True,'',''),('现有交办原文重述',True,'，并将检验记录交质控岗',''),
 ('收件后的额外动作',False,'，收件之后登记造册',''),
 ('附条件的额外交付',False,'，如需则另交档案室一份',''),
 ('另交扫描件',False,'，另给分管科室扫描件一份',''),
 ('跨句再寄',False,'。请再送审核科两份',''),
 ('跨句周期',False,'。每隔十四天复做一次',''),('后续省略动词',False,'，以后双周一次',''),
 ('归并要求',False,'，收件方随后合并编制月表',''),('材料明示具名汇总',True,'，由质控岗统一汇总','由质控岗统一汇总。'),
 ('作用域前缀',False,'','本轮的检验记录免报。'),('前置豁免',False,'','免报此次检验记录。'),
 ('带期限的免报',True,'','检验记录每两周免报。'),('另一交付物免报',True,'','本次巡查清单免报。'),
 ('同物指代',False,'','上述记录免报。'),('多个交付物同类指代不明',False,'','请将巡查记录交复核岗。该记录免报。'),
 ('说明性质量语',True,'，确保记录准确','')]
rows=[]
for name,want,addition,source in cases:
    d=deepcopy(data)
    d['references'][0]['text']+='。'+source
    validation=validate(d,raw.replace(key,key+addition))['validation']
    rows.append(dict(case=name,expected=want,allowed=validation['ok'],source=d['references'][0]['text'],body=raw.replace(key,key+addition),issues=validation['issues']))
(dest/(variant+'-independent-expansion.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
print(variant,[r['case'] for r in rows if r['expected']!=r['allowed']])
if variant=='candidate2':assert all(r['expected']==r['allowed'] for r in rows)
