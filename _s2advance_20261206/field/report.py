"""Consolidate previously verified waves; never submit or alter a task."""
from collections import Counter
from pathlib import Path
import json
import math
import sys
import sqlite3
from contextlib import closing
ROOT=Path(__file__).resolve().parent
def read(p):return json.loads(p.read_text('utf8'))
def save(p,v):p.write_text(json.dumps(v,indent=2,ensure_ascii=False),encoding='utf8')
def pct(v):
    return '/'.join('未达' if v[x] is None else f"{v[x]:.2f}" for x in ('all_p50','all_p95'))

def main():
    waves=sorted((ROOT/'live').glob('[1-4]-*'))
    result=[]
    directed=[]
    zero=[]
    summary={}
    markdown=['# 同机封签小波次实测','',
        '50 次浏览器提交，5 路先基线后候选，20 路顺序反转。输入真值使用冻结材料包。每行以所有点击作分母，缺失排末。可编辑和可送审可重叠。正文另报实测视口内正文段落。','',
        '|波次/分层|提交|正文/实际可见/可编辑|可送审/≤180秒|正文P50/P95秒|可送审P50/P95秒|首屏r1|不足首屏待补|',
        '|---|---:|---|---|---|---|---:|---:|']
    for work in waves:
        rows=read(work/'verified-cases.json')
        groups=read(work/'summary.json')
        recon=read(work/'route-reconciliation.json')
        arrivals=[]
        for i,r in enumerate(rows):
            r.update(wave=work.name,ordinal=i,load=int(work.name.split('-')[2]),variant=work.name.split('-')[1])
            tim=[json.loads(l) for l in Path(r['timeline']).read_text('utf8').splitlines()]
            request=next((e for e in tim if e['kind']=='request'),{})
            r['request_ms']=request.get('ms')
            for sess in r['session_evidence']:
                path=Path(sess['path']).parent
                ev=[json.loads(line) for line in (path/'events.jsonl').read_text('utf8').splitlines()]
                if r['revision_count']==0:
                    final=next((e.get('reason',{}) for e in reversed(ev) if e['type']=='final'),{})
                    zero.append(dict(wave=work.name,case=r['case'],task=r['task'],http=r['http_status'],
                        true_sufficient=r['sufficient'],session=sess['session'],original_events=str(path/'events.jsonl'),
                        native_end=final.get('kind'),timed_out=sess['timed_out'],error=final.get('error',{}).get('message','').splitlines()[:1],
                        executed_tools=[e['tool'] for e in ev if e['type']=='tool_call'],write_attempts=sess['write_attempts']))
                if sess['stage']!='revise' or not sess['operation_matches']:continue
                with closing(sqlite3.connect((work/'runtime/review.db').resolve().as_uri()+'?mode=ro',uri=True)) as db:
                    revs=db.execute('select revision,parent_revision,content_digest,dsh_session_id,artifact_path from revisions where task_id=? order by revision',(r['task'],)).fetchall()
                by_rev={rev[0]:rev for rev in revs}
                written=[]
                for rev,parent,sha,sid,artifact in revs:
                    if sid!=sess['session']:continue
                    auth=r['native_revision_evidence'].get(str(rev),[])
                    written.append(dict(rev=rev,parent_revision=parent,sha256=sha,parent_sha256=by_rev[parent][2] if parent in by_rev else None,
                        digest_matches_claim=parent in by_rev and by_rev[parent][2]==sess['repair_parent_digest'],
                        receipt_matches=[sha,sid] in auth,artifact=str(work/'runtime'/artifact)))
                directed.append(dict(wave=work.name,case=r['case'],task=r['task'],true_sufficient=r['sufficient'],
                    operation=r['operation_bound'],session=sess['session'],meta=sess['path'],elapsed_s=sess['elapsed_s'],
                    parent_claim_sha=sess['repair_parent_digest'],write_attempts=sess['write_attempts'],actually_written=written,
                    first_revision=r['first_revision'],editor=r['editable_s'] is not None,ready=r['ready_s'] is not None,
                    same_revision_pending=r['same_revision_pending'],audit_rows=r['reviews'],terminal_state=r['terminal_state']))

            arrivals.append(dict(case=r['case'],ordinal=i,click_ms=r['clicked_ms'],request_ms=r['request_ms']))
            result.append(r)
        save(work/'browser-arrivals.json',dict(nominal=[r['case'] for r in arrivals],
            clicks=sorted(arrivals,key=lambda x:x['click_ms']),network=sorted(arrivals,key=lambda x:x['request_ms']),
            click_spread_ms=max(r['click_ms'] for r in arrivals)-min(r['click_ms'] for r in arrivals)))
        probe=ROOT/'button-probes'/work.name/'result.json'
        pending=[r for r in rows if r['same_revision_pending'] and r['ready_s'] is not None]
        buttons=[r for r in rows if r['ready_s'] is not None and not r['same_revision_pending']]
        assert len(pending)+len(buttons)==groups['all']['ready']['n']
        summary[work.name]=dict(groups=groups,route=recon,same_revision_ready_pending=len(pending),
            checked_button_only=len(buttons),ready_pending_cases=[r['case'] for r in pending],
            only_button_cases=[r['case'] for r in buttons],copy_submit_checks=read(probe) if probe.exists() else None)
        for key,v in groups.items():
            markdown.append(f"|{work.name}/{key}|{v['n']}|{v['body']['n']}/{v['visible']['n']}/{v['editable']['n']}|{v['ready']['n']}/{v['ready']['le180']}|{pct(v['body'])}|{pct(v['ready'])}|{v['r1']}|{v['first_viewport_basis']}|")
    markdown+=['','每波浏览器按同一名义序位异步发起，到达先后和毫秒级离散程度见各波 browser-arrivals.json。此安排控制题目与负载，真实的网络排序由浏览器与系统调度决定。']
    assert len(result)==50
    assert len({(r['wave'],r['case']) for r in result})==50
    for n in [5,20]:
        l=[r for r in result if r['load']==n and r['variant']=='baseline']
        h=[r for r in result if r['load']==n and r['variant']=='candidate']
        for a,b in zip(l,h):
            assert a['case']==b['case'] and read(Path(a['timeline']).parent/'input.json')==read(Path(b['timeline']).parent/'input.json')
    markdown+=['','同题配对键为并发和材料 ID。首次视口取同一版出现时的正文字符，实际可见累计列允许首屏后仍在自动观测期首次可见。具体位置见每例的 initial_viewport。可送审核对同版、程序校验、原生回执和库盘摘要；人工认可另需逐案审读。','',
        '分层分位、成功样本分位、原生会话及写尝试、审核数和各波 Pacer 对账见 summary.json 和 ledger-50.json。引擎成功计数、Pacer 放行数、DSH step 的口径分别记录；Pacer 队列窗口没有可逐次关联到浏览器任务的公共请求 ID。']
    markdown+=['','## 实际入审与可送审按钮','',
        '|波次|原始同版可送审|其中已显示同版待审|仅有效按钮|复制件实点后新增同版待审|','|---|---:|---:|---:|---|']
    for name,item in summary.items():
        copy=item['copy_submit_checks']
        out=(str(sum(t['new_same_revision_pending'] for t in copy['trials']))+'/'+str(len(copy['trials']))) if copy else '未核'
        markdown.append(f"|{name}|{item['groups']['all']['ready']['n']}|{item['same_revision_ready_pending']}|{item['checked_button_only']}|{out}|")
    markdown+=['','复制件审核单不计入原始送审、实际入审成功数或原始时延。原库与复制件在实点前按任务核对审核行，实点后再次核对原库。']
    special=dict(zero_versions=zero,directed_sessions=directed)
    save(ROOT/'repair-and-zero.json',special)
    markdown+=['','## 原生定向修订及零落稿','',
        'repair-and-zero.json 给出每次定向修订的父版本摘要、DB 亲子关系、原生回执、磁盘路径、首屏版本与审核行。零落稿保留了最后一次原生终态及所有已执行工具。','',
        '|波次/题号|任务|修订写尝试/实写|首屏版|同版可送审/已入审|','|---|---|---|---:|---|']
    for d in directed:
        markdown.append(f"|{d['wave']}/{d['case']}|{d['task']}|{d['write_attempts']}/{len(d['actually_written'])}|{d['first_revision']}|{int(d['ready'])}/{int(d['same_revision_pending'])}|")
    save(ROOT/'ledger-50.json',result);save(ROOT/'summary.json',summary)
    (ROOT/'report.md').write_text('\n'.join(markdown)+'\n',encoding='utf8')
if __name__=='__main__':main()
