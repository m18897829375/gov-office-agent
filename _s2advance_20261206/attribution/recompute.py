"""Run with Python 3 from any directory; all output stays beside this script."""
import hashlib
import json
import math
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
QA = ROOT / '_s2repair_20261205/qa/field-independent/day-20261206/final'


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding='utf8').splitlines() if line.strip()]


def rel(path):
    return str(Path(path).resolve().relative_to(ROOT)).replace(chr(92), '/')


def save(name, obj):
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf8')


def digest(data):
    return 'sha256:' + hashlib.sha256(data).hexdigest()


def distribution(values):
    observed = sorted(v for v in values if v is not None)
    def rank(total, q):
        pos = math.ceil(q * total)
        return observed[pos-1] if 0 < pos <= len(observed) else None
    return dict(n=len(observed), within180=sum(v<=180 for v in observed),
                all50=rank(len(values), .5), all95=rank(len(values), .95),
                seen50=rank(len(observed), .5), seen95=rank(len(observed), .95))


# Independent reading of each flagged full draft. Administrative quality adjectives
# alone do not add a new deliverable. Explicit additional duties are identified here.
EXTRAS = {
    (5,24): '报告本应由发文机关向上级陈述，第三段却请收文机关将办理情况报至自身；“确认结果”也超出仅登记事实。',
    (5,34): '将统一汇总另行指派给资料岗。',
    (5,46): '要求业务组指定专人负责。',
    (5,61): '要求发现问题及时反馈并登记。',
    (5,67): '强制由业务组负责人签字确认。',
    (20,37): '发现问题应及时反馈并纠正。',
    (20,58): '指定专人，并要求资料岗汇总与核对。',
    (20,61): '发现问题及时记录并反馈。',
}
bindings = read(QA/'bindings.json')
raw = lines(QA/'ledger.jsonl')
groups = defaultdict(list)
for idx, row in enumerate(raw, 1):
    category, ver, load = row['cell'].split('-')[:3]
    if category not in ('main','bridge') or not row['completed_wave']:
        continue
    folder = ROOT/row['path']
    events = lines(folder/'timeline.jsonl')
    request_input = read(folder/'input.json')
    ref = request_input['references'][0]
    el = request_input['elements']
    doc = request_input['doc_type']
    truth = {'通知':'并将登记结果交资料岗', '报告':'向演练县办公室报告办理情况','请示':'应先向演练县办公室申请同意'}[doc]
    enough = (truth in ref['text'] and el['deadline'] in ref['text'] and
              el['contact']['phone'] in ref['text'] and el['basis']==['《'+ref['title']+'》第三条'])
    entry = dict(case=row['case_id'], load=int(load), version=ver, wave=row['wave'],
                 ledger_line=idx, folder=rel(folder), task=row['task_id'], binding=row['task_binding'],
                 input_sha=digest(json.dumps(request_input,ensure_ascii=False,sort_keys=True).encode()),
                 material='充分' if enough else '未知', http=row['http'],
                 body_rev=row.get('body_revision'), backend_s=row.get('backend_s'),
                 terminal=events[-1]['kind'])
    start=next(v['ms'] for v in events if v['kind']=='submit')
    for key in ('http','body','editable','ready'):
        valid=[e for e in events if e['kind']==key and (key=='http' or
               (e.get('task_id')==row['task_id'] and e.get('rev')==row.get(key+'_revision')))]
        entry[key+'_s']=(valid[0]['ms']-start)/1000 if valid else None
        if key!='http':
            assert entry[key+'_s']==row.get(key+'_s'), (entry,key)
    groups[int(load),ver].append(entry)

metrics={}
for (load,ver), cases in sorted(groups.items()):
    assert len(cases)==len({c['case'] for c in cases})==60
    metrics[f'{load}-{ver}']=dict(n=len(cases),http_status=Counter(c['http'] for c in cases),
        material=Counter(c['material'] for c in cases),r1=sum(c['body_rev']==1 for c in cases),
        **{key:distribution([c[key+'_s'] for c in cases]) for key in ('http','body','editable','ready','backend')})
save('metrics.json',metrics)
save('comparison-480.json',[c for cases in groups.values() for c in cases])

losses=[]
for load in (5,20):
    rt=Path(bindings[f'main-D-{load}']['prepared'])/'runtime'
    db=sqlite3.connect((rt/'review.db').as_uri()+'?mode=ro&immutable=1',uri=True)
    db.row_factory=sqlite3.Row
    sessions={read(f)['business_task_id']:f for f in (rt/'dsh').glob('*/meta.json')}
    journal=lines(rt/'journal.ndjson')
    for c in groups[load,'D']:
        if c['ready_s'] is not None:
            continue
        tid=c['task']; folder=ROOT/c['folder']; native=sessions[tid].parent
        meta=read(native/'meta.json'); ui=lines(folder/'timeline.jsonl')
        nativefile=native/'session.v4.jsonl'
        native_rows=lines(nativefile) if nativefile.exists() else []
        ev=lines(native/'events.jsonl')
        sid=next(v['sessionId'] for v in ev if v['type']=='session')
        assert not native_rows or native_rows[0]['id']==sid
        http=next(v for v in ui if v['kind']=='http')
        if c['http']!=201:
            assert str(native/'meta.json') in http['response']['error']['message']
        else:
            assert http['task_id']==tid
        calls={};receipts=[];errors=[];attempts=[]
        for n,v in enumerate(ev,1):
            if v['type']=='tool_call':
                calls[v['callId']]=v['tool']
                if v['tool'].endswith(('biz_draft_write','biz_revision_revise')):
                    attempts.append(n)
            if v['type']!='tool_result':
                continue
            try: result=json.loads(v['result'])
            except (ValueError,TypeError): continue
            if not isinstance(result,dict): continue
            if result.get('error'):
                errors.append(dict(line=n,tool=calls.get(v['callId']),error=result['error']))
            if 'artifact' in result and result.get('tool') in ('biz.draft.write','biz.revision.revise') and result.get('ok'):
                receipts.append(dict(line=n,call=v['callId'],revision=result['revision'],
                    task=result['task_id'],sha=result['artifact']['sha256'],dedup=result.get('dedup_hit'),
                    replay=result.get('replay'),key=result['idempotency_key']))
        audit=[dict(line=n,id=v['id'],phase=v['phase'],key=v['payload'].get('idempotency_key'),
                    tool=v['payload'].get('tool'),digest=v['digest']) for n,v in enumerate(journal,1) if v['task_id']==tid]
        revisions=[]
        for row in db.execute('select revision,dsh_session_id,content,content_digest,artifact_digest,artifact_path from revisions where task_id=? order by revision',(tid,)):
            artifact=rt/row['artifact_path']; sha=digest(artifact.read_bytes())
            matches=[r for r in receipts if r['revision']==row['revision'] and r['task']==tid and not r['dedup'] and not r['replay'] and r['sha']==sha]
            commit=[x['id'] for x in audit if x['phase']=='commit' and any(x['key']==r['key'] for r in matches)]
            assert sha==row['artifact_digest']==row['content_digest']==digest(row['content'].encode())
            revisions.append(dict(revision=row['revision'],db_session=row['dsh_session_id'],sha=sha,
                disk=rel(artifact),receipt_lines=[r['line'] for r in matches],journal_commits=commit))
        files=list((rt/'artifacts'/tid).glob('*/draft.md'))
        assert len(revisions)==len(files)
        final=next((v['reason'] for v in reversed(ev) if v['type']=='final'),{})
        msg=final.get('error',{}).get('message','').split('\n')[0]
        detail={};extra=EXTRAS.get((load,int(c['case'].split('-')[1])))
        if c['body_rev']:
            head=read(folder/'detail.json')['task']['head']
            assert head['revision']==c['body_rev'] and head['dsh_session_id']==sid
            assert [i['field'] for i in head['validation']['issues']]==['报送']
            ref=read(folder/'input.json')['references'][0]
            detail=dict(basis=ref['text'],draft=head['content'],issues=head['validation']['issues'],
                        secondary=extra,detail=rel(folder/'detail.json'))
            category='材料外义务（混合）' if extra else '有据交办误拦'
            if (load,int(c['case'].split('-')[1]))==(5,24):
                category='材料外义务（报告主体偏移）'
        elif not revisions:
            category='零落稿'
        elif all(len(r['receipt_lines'])==1 and r['journal_commits'] for r in revisions):
            category='已落稿但会话失败'
        else:
            category='已落稿，部分版本证据无法绑定'
        pairs={}
        for ver in 'ABC':
            peer=next(r for r in groups[load,ver] if r['case']==c['case'])
            assert c['input_sha']==peer['input_sha']
            pairs[ver]={k:peer[k] for k in ('ledger_line','wave','http','body_rev','ready_s')}
        losses.append(dict(**c,category=category,native_session=sid,meta=rel(native/'meta.json'),
            native=rel(nativefile) if nativefile.exists() else None,native_end_seq=native_rows[-1].get('seq') if native_rows else None,
            events=rel(native/'events.jsonl'),journal=rel(rt/'journal.ndjson'),db=rel(rt/'review.db'),
            ui_kinds=[v['kind'] for v in ui],exit=meta['exit_code'],timeout=meta['timed_out'],
            native_final=final.get('kind'),native_error=msg,write_attempt_lines=attempts,
            distinct_bodies=len({r['sha'] for r in revisions}),revisions=revisions,receipts=receipts,
            tool_errors=errors,journal_rows=audit,peers=pairs,**detail))
    db.close()
save('losses-36.json',losses)
print(Counter((r['load'],r['category']) for r in losses))
# Rebuild concise human-readable report from the inspected records.
def pair(v):
    return '/'.join('未达' if v[k] is None else f'{v[k]:.2f}' for k in ('all50','all95'))

report=['# E233 单机同题对照与冻结 D 逐案归因','',
 '39924 同日按波次和序位重放，20 路 A/B/C 各含同日桥接的 20 题。全表 480 次，D 有 120 次。每格 60 份合成输入均在指定条款中匹配文种动作、依据、期限及联系方式，充分/不足/未知均为 60/0/0。独立缺材料诊断在表外。浏览器点击起算，最近秩，缺失排末。可编辑与可送审控件可同时出现。成功样本分位、各项 180 秒计数见 metrics.json。','',
 '|并发/版|正文|可编辑|可送审|≤180秒可送审|首屏r1|正文全分母 P50/P95 秒|送审全分母 P50/P95 秒|HTTP 201/502/504|',
 '|---|---:|---:|---:|---:|---:|---|---|---|']
for k,v in metrics.items():
    http='/'.join(str(v['http_status'][s]) for s in (201,502,504))
    report.append(f"|{k}|{v['body']['n']}|{v['editable']['n']}|{v['ready']['n']}|{v['ready']['within180']}|{v['r1']}|{pair(v['body'])}|{pair(v['ready'])}|{http}|")
report+=['','## D 的 36 份损失','',
 '|主归因|5路（损失17/60）|20路（损失19/60）|可追溯原案|','|---|---:|---:|---|',
 '|已落稿但会话失败|2|4|5路 field-32，504，r1、r2 均有非重放回执、提交审计与相符磁盘摘要|',
 '|零落稿|0|4|20路 field-67 的写调用参数解码失败，未进入写工具|',
 '|证据无法绑定／仅渲染失效|0/0|0/0|10 次均收到错误响应，未观察到成功响应后渲染丢失|',
 '|有据交办误拦，全文未发现实质越界|10|8|20路 field-28，同收件人、同对象、同动作，校验仅报新增报送|',
 '|材料外义务或事实，含同义交办误报|5|3|5路 field-34 新增资料岗统一汇总；field-24 是报告主体偏移，另 7 案中交付本身有据|',
 '|真缺依据／其他或未知主因|0/0|0/0|主比较不含预设不足输入|','',
 '6 次落稿会话失败，原生会话中共有 9 个非重放独立版本（2+3+1+1+1+1），均由唯一非去重回执、同请求审计 commit、库内正文和磁盘 SHA-256 逐版确认。失败版本库内原生会话列可能为空，重建绑定由 HTTP 异常 meta 路径、业务任务 ID 和原生回执完成。历史交付代码能否直接使用这一离线绑定须另验。5 次在询问工具参数 JSON 解码时报错，另外 1 次为 504，DSH 明示超时，没有原生 final。','',
 '4 次零落稿均在 20 路。field-26、73 在初次校验后触达 max-tokens（末步各 8192 output tokens），field-38 在询问工具参数 JSON 解码时报错，field-67 在写工具参数解码时报错。四者均无执行成功的写操作、DB 版本及磁盘稿。解析错误定位于原生终态；模型生成异常的更深原因未知。','',
 '26 次均在当前可见版本看到单条“正文新增报送要求”提示。核对完整正文、办理条款与要素表后，18 次只有可支持交办，另 8 次还存在额外义务或事实。不得将替换报送关键词等同于整稿通过。对命名的人、对象、频率、主体变动及新增明确操作逐项核查；一般准确完整措辞与引用既有联系人未计为新增独立办理流程。此为材料一致性复核，未取得真实机关签阅。','',
 'E234 机制旁证单列。C-entry 5 份中 1 次已落稿恢复、1 次零落稿，3 个候选合计 5/5 已落稿自然异常恢复、另 1 次零落稿 502。见 _s2repair_20261205/field/post-entry/observation-1796531240579379800/summary.json。该批未进入本表各分母。','',
 '## 逐案索引','',
 '完整原文、原生会话、数据库查询用任务 ID、写入回执行、审计提交序号、磁盘摘要、同题 A/B/C 终态均见 losses-36.json。比较组已逐请求核对输入规范化摘要；同题可送审仅是程序观察。','',
 '|并发/题号|任务|终态|主归因|补充|A/B/C同题可送审|','|---|---|---|---|---|---|']
for r in losses:
    note=r.get('secondary') or r['native_error'] or ('超时' if r['timeout'] else r['native_final']) or ''
    peers='/'.join('是' if x['ready_s'] is not None else '否' for x in r['peers'].values())
    state=f"HTTP {r['http']} / "+(f"可编辑 r{r['body_rev']}" if r['body_rev'] else '无正文')
    report.append(f"|{r['load']}/{r['case']}|{r['task']}|{state}|{r['category']}|{note}|{peers}|")
(OUT/'report.md').write_text('\n'.join(report)+'\n',encoding='utf8')
