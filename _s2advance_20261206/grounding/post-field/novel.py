from pathlib import Path
from copy import deepcopy
import hashlib,json,re,sys
out=Path(__file__).resolve().parent
root=out.parents[2]
version=sys.argv[1]
h=(out/'candidate3' if version=='candidate3' else out.parent/'candidate2')/'harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
baseline=root/'_s2repair_20261205/field/post-entry/observation-1796531240579379800/D-debug4/diag-04/input.json'
data=json.loads(baseline.read_bytes())
data['elements'].pop('deadline')
data['elements'].update({'issuing_agency':'红枫事务中心','main_recipient':'各红枫核查组','subject':'核验证照清单','basis':['《核验交办单》第一条'],'contact':{'name':'红枫收文岗','phone':'0000-00000001'}})
waiver='本事项不要求每月报送核验情况'
grant='并将核验记录交收文岗'
prefix='第一条　各红枫核查组负责核验证照清单，'+grant+'。联系人：红枫收文岗，0000-00000001。'
data['references']=[{'doc_id':'local','title':'核验交办单','text':prefix+waiver+'。'}]
rows=[]
def record(name,want,body,d,extra=None):
    result=validate(d,body)['validation']
    rows.append(dict(case=name,expected=want,allowed=result['ok'],body=body,inputs=d,issues=result['issues'],**(extra or {})))
handoff='请将核验记录报送至红枫收文岗。'
for name,want,claim,source in [
    ('同项不同否定词',True,'无须每月报送核验情况',waiver),
    ('本次限定',True,'本次不需每月报送核验情况',waiver),
    ('改变对象',False,'无需每月报送办结情况',waiver),('改变动词',False,'无需每月上报核验情况',waiver),
    ('改变频次',False,'无需每日报送核验情况',waiver),('取消频次',False,'无需报送核验情况',waiver),
    ('扩大为全免',False,'核验记录免报',waiver),('变成禁止',False,'不得每月报送核验情况',waiver),
    ('去除原条件',False,'无需每月报送核验情况','仅限夜班，无需每月报送核验情况'),
    ('遗漏但书',False,'无需每月报送核验情况',waiver+'，但汛期除外'),
    ('自立范围',False,'全县部门，无需每月报送核验情况',waiver),
    ('相反有效交办',False,'无需每月报送核验情况',waiver+'。请每月报送核验情况'),
    ('新收件岗统筹',False,'相关工作由红枫收文岗负责统筹协调',waiver),
    ('更换协调责任人',False,'复核中心负责协调',waiver+'。稽核中心负责协调'),
    ('收件并不授权主持',False,'收文岗牵头协调',waiver),
    ('明示协调职责',True,'由红枫收文岗牵头协调',waiver+'。由红枫收文岗牵头协调'),
    ('有材料仍不得报',False,'请将核验记录及时报送至红枫收文岗',waiver+'。本次核验记录免报')
]:
    d=deepcopy(data);d['references'][0]['text']=prefix+source+'。'
    record(name,want,handoff+claim+'。',d)
# Earlier deployment archive, verbatim public source; the local collection task and actor mutation are experimental fixtures.
for folder,title,clause,wrong in [
  ('02-s2-real-0002','国务院批转国务院机电产品出口办公室关于“八五”期间进一步扩大机电产品出口意见的通知','由机电产品进出口商会负责协调','由红枫收文岗负责协调'),
  ('08-s2-real-0006','国务院关于进一步贯彻实施《中华人民共和国行政处罚法》的通知','司法部要加强统筹协调监督','红枫收文岗要加强统筹协调监督')]:
    path=root/'_s2perf_20261204/runner/cells/baseline-direct-n20'/folder/'request.json'
    doc=next(r for r in json.loads(path.read_bytes())['input']['references'] if r['title']==title)
    assert clause in doc['text'] and wrong not in doc['text']
    reference_label = '国发〔2021〕26号' if folder.endswith('0006') else title
    assert reference_label in doc['text']
    d=deepcopy(data);d['references'].append({**doc,'title':reference_label,'doc_id':'authentic'});d['elements']['basis'].append('《'+reference_label+'》')
    # Exercise validation on the historical public clause alongside an authorized
    # collection action. Source dates are not a claim of current policy validity.
    meta=dict(archive=str(path.relative_to(root)),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    record(folder+'公开原文',True,handoff+clause+'。',d,meta)
    record(folder+'改派收文岗',False,handoff+wrong+'。',d,meta)
(out/(version+'-novel.json')).write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
print(version,[(r['case'],r['issues']) for r in rows if r['expected']!=r['allowed']])
