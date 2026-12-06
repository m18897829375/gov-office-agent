from pathlib import Path
import json,sys,hashlib
from copy import deepcopy
out=Path(__file__).resolve().parent
root=out.parents[1]
label=sys.argv[1]
exp=root/'_s2repair_20261205'
base= exp/'entryfix-20261206/D-debug4' if label=='before' else out/'candidate'
h=base/'harness-v1'
sys.path[:0]=[str(h),str(h/'src'),str(h/'tests')]
from test_notice_first_draft import validate
from scenarios.validators import _notice_duty_issues
def dump(name,v):(out/name).write_text(json.dumps(v,ensure_ascii=False,indent=2),encoding='utf8')
obs=exp/'field/post-entry/observation-1796531240579379800/D-debug4'
replay=[]
for key in ('diag-02','diag-04','diag-06','field-13','field-34'):
    path=obs/key/'detail.json'
    task=json.loads(path.read_bytes())['task']
    head=task.get('head')
    if not head:continue
    body=head['output']['model_raw']
    replay.append(dict(case=key,file=str(path.relative_to(root)),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),task=task['id'],revision=head['revision'],session=head['dsh_session_id'],body=body,validation=validate(task['input'],body)['validation']))
dump(label+'-historical.json',replay)
data=json.loads((obs/'diag-04/input.json').read_bytes())
data=json.loads(json.dumps(data,ensure_ascii=False).replace('登记结果','复核清单').replace('演练','松溪').replace('资料岗','归档岗'))
body='请将复核清单及时报送至松溪归档岗'
ref=data['references'][0]['text']
def sample(key,expected,text=body,source=ref):
    d=deepcopy(data)
    d['references'][0]['text']=source
    issues=_notice_duty_issues(text,d)
    return dict(case=key,expected=expected,allowed=not issues,body=text,source=source,issues=issues)
rows=[
sample('及时具名',True),sample('原文短称',True,body.replace('松溪归档岗','归档岗')),sample('常规交付',True,body.replace('及时','')),sample('不相干免报',True,source=ref+'。会商报告免报。'),
sample('换接收方',False,body.replace('松溪归档岗','后勤岗')),sample('新增频率',False,body.replace('及时','每周')),sample('加接收方',False,body+'和后勤岗'),sample('同句抄送',False,body+'，并抄送后勤岗'),sample('同句另报',False,body+'，并将复核清单报送至后勤岗'),sample('同句汇总',False,body+'，由松溪归档岗统一汇总'),sample('另句汇总',False,body+'。复核清单由松溪归档岗统一汇总'),sample('同句添条件',False,body.replace('请将','请审核后将')),sample('换对象',False,body.replace('复核清单','复核报告')),sample('明确免报',False,source=ref+'。复核清单免报。'),sample('禁止向接收方报送',False,source=ref+'。不得将复核清单及时报送至松溪归档岗。'),sample('历史无交办',False,source=ref.replace('并将','去年曾将')),sample('自行免报',False,body+'。复核清单免报。'),sample('有依据的汇总',True,body+'。由松溪归档岗统一汇总',ref+'。由松溪归档岗统一汇总。')]
dump(label+'-holdout.json',rows)
print(label,[(r['case'],r['allowed']) for r in rows if r['expected']!=r['allowed']],[(r['case'],r['validation']['ok']) for r in replay])
import csv
blind=out.parent/'review/historical-blind'
key={r['id']:r for r in json.loads((blind/'key.json').read_bytes())}
labels={r['id']:r for r in csv.DictReader((blind/'judgments.tsv').read_text(encoding='utf-8-sig').splitlines(),delimiter='\t')}
first=[]
for row in json.loads((blind/'packets.json').read_bytes()):
    k=key[row['id']]
    result=validate(row['material'],row['draft'],False)['validation']
    first.append(dict(id=row['id'],revision=k['revision'],case=Path(k['path']).name,source=k['path'],cell=k['cell'],ready=k['ready'],judgment=labels[row['id']],body_sha256=hashlib.sha256(row['draft'].encode()).hexdigest(),validation=result))
dump(label+'-blinded-first.json',first)
for ready in [False,True]:
    print('ready',ready,[(r['case'],r['judgment']['decision'],[i['message'] for i in r['validation']['issues']]) for r in first if r['ready']==ready and ((r['judgment']['decision']=='supported')!=r['validation']['ok'])])
# Additional controls vary the task, author, object, receiver, document and cadence.
seed=json.loads((obs/'diag-04/input.json').read_bytes())
novel=json.loads(json.dumps(seed,ensure_ascii=False).replace('东区资料室值班簿整理','山口流量复核').replace('登记结果','观测记录').replace('资料岗','测量岗').replace('演练','江源'))
newref=novel['references'][0]['text']
src='请将观测记录及时报送至江源测量岗'
extra=[]
for genre in ('通知','报告','请示'):
    def add(case,ok,body,source=newref):
        d=deepcopy(novel)
        d['doc_type']=genre
        d['references'][0]['text']=source
        issues=_notice_duty_issues(body,d)
        extra.append(dict(genre=genre,case=case,expected=ok,allowed=not issues,issues=issues,body=body,source=source))
    add('实名',True,src)
    add('范围词来自任务',True,src.replace('观测记录','复核后的观测记录'))
    add('先有具名交付再重述',True,src+'。按时完成报送任务。')
    add('无前件',False,'按时完成报送任务。')
    add('报告对象替换',False,src.replace('观测记录','检修记录'))
    add('取同文另一业务名词',False,src.replace('观测记录','办理观测记录'))
    add('新增责任',False,src+'，发现问题应及时反馈并登记。')
    add('书面签字',False,src+'，负责人签字确认。')
    add('指定岗位',False,src+'。应指定专人办理。')
    add('另人收件',False,src+'，同时转交复核处。')
    add('前句频率',False,'每周一次，'+src)
    add('变更后重述',False,src+'。每日按时完成报送任务。')
    add('明确免报',False,src,newref+'。免报观测记录。')
    add('取消特定频次',True,src,newref+'。每周免报观测记录。')
    add('不同对象豁免',True,src,newref+'。核验清单免报。')
    add('条件性源',False,src,newref.replace('并将','如果需要则将'))
    add('同句两项均授权',True,src+'，并将流量报表报送至审核科。',newref+'。请将流量报表报送至审核科。')
    add('样式材料孤证',False,src,newref.replace('并将观测记录交测量岗','不再安排其他事项'))
dump(label+'-generalization.json',extra)
print('generalization',len(extra),[(r['genre'],r['case']) for r in extra if r['allowed']!=r['expected']])
