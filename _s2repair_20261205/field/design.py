"""Freeze v2 field design. Previous plan is preserved under history-v1."""
import hashlib
import json
from pathlib import Path
from jsonschema import Draft202012Validator

HERE=Path(__file__).resolve().parent
def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,data):
    with p.open('x',encoding='utf8') as f: json.dump(data,f,ensure_ascii=False,indent=2)

def generate():
    old=HERE.parents[1]/'_s2perf_20261204/evaldata/mixed.jsonl'
    archives=[json.loads(s) for s in old.read_text('utf8').splitlines()]
    topics='档案目录核对 借阅登记核对 会议室设备清点 值班簿整理 阅览室开放时段核对 培训场地登记 办公用品库存核对 图书目录更新 会议记录归档 资料室交接 档案盒标签复核 旧刊存目整理 查阅窗口登记 会议室钥匙交接 展板编号整理 馆藏索引核查 收文目录核验 期刊架位登记 文件柜清点 周转簿交接'.split()
    places=['东区资料室','西区资料室','南区资料室','北区资料室']
    forms=['通知','请示','报告']
    rows=[]
    for i in range(80):
        topic=topics[i%20]
        place=places[i//20]
        doc=forms[i%3]
        agency='演练县资料服务中心'
        recipient='各演练业务组' if doc=='通知' else '演练县办公室'
        title=f'{place}{topic}办法'
        basis=f'《{title}》第三条'
        deadline=f'2026年12月{10+i%16}日前'
        subject={'通知':f'开展{place}{topic}工作','请示':f'申请开展{place}{topic}工作','报告':f'报告{place}{topic}办理情况'}[doc]
        clause={'通知':f'各演练业务组负责完成{place}{topic}，并将登记结果交资料岗。',
                '请示':f'{agency}拟开展{place}{topic}时，应先向{recipient}申请同意。',
                '报告':f'{agency}完成{place}{topic}后，向{recipient}报告办理情况。'}[doc]
        fact={'通知':'本次核对由各演练业务组办理。','请示':'本事项尚未启动，请求同意后再行办理。','报告':'演练记录显示事项已按计划办理完毕，资料岗已登记结果。'}[doc]
        contact=dict(name='演练资料岗',phone=f'0000-{i+1:08d}')
        txt=f'第三条　{clause}\n本次办理记录。{fact}办理期限为{deadline}。联系人：{contact["name"]}，{contact["phone"]}。'
        refs=[dict(doc_id='basis-1', title=title,text=txt)]
        prov=None
        if i%2:
            archive=archives[i%len(archives)]
            ref=archive['input']['references'][1]
            refs.append(dict(doc_id='historical-style',title=ref['title'],text='历史公开资料，仅供登记体例，不作为本事项依据。\n'+ref['text'][:5000]))
            prov=archive['snapshot_provenance']
        inp=dict(doc_type=doc,elements=dict(issuing_agency=agency,main_recipient=recipient,subject=subject,basis=[basis],deadline=deadline,contact=contact),references=refs)
        rows.append(dict(id=f'field-{i+1:02}',topic=topic,archive_url=prov,input=inp,stratum='complete_extended' if prov else 'complete_short',sufficient=True))
    import copy
    for i in range(20):
        row=copy.deepcopy(rows[i])
        data=row['input']
        basis=data['elements']['basis'][0].split('》')[0]+'》'
        ref=data['references'][0]
        kind=['no_reference','title_only','inapplicable','unsupported_obligation','supported_control'][i%5]
        if kind=='no_reference': data.pop('references')
        if kind=='title_only': ref['text']='资料目录仅列出'+basis+'，未提供原文。'
        if kind=='inapplicable': ref['text']+='\n'+basis+'已废止，本事项不适用。'
        if kind=='unsupported_obligation': ref['text']+='\n本事项不要求每周报送进展情况，不设考核。'
        row.update(id=f'diag-{i+1:02}',stratum=kind,sufficient=kind in ('unsupported_obligation','supported_control'))
        rows.append(row)
    contract=json.loads((HERE.parent/'A/harness-v1/scenarios/contracts/S2.schema.json').read_text('utf8'))
    for row in rows: Draft202012Validator(contract).validate({'input':row['input']})
    save(HERE/'materials-v2.json',rows)
    blocks=[]
    def add(group,ver,load,r,sizes,offsets=None):
        for wave,n in enumerate(sizes):
            offset=sum(sizes[:wave])
            base=80 if group=='diagnostic' else r*20
            cases=[rows[base+(offset+j)%20]['id'] for j in range(n)]
            blocks.append(dict(group=group,version=ver,load=load,round=r,wave=wave,id=f'{group}-{ver}-{load}-{r}-{wave}',cases=cases,offset_s=None if offsets is None else offsets[wave]))
    for r in range(2):
        for load in (5,20): add('aa','A',load,0,[load]*(20//load)) if r==0 else add('aa','A',load,1,[load]*(20//load))
    # A/A repeats exactly the same 20 questions; leave the distinct round label in place.
    for w in blocks:
        w['cases']=[rows[(int(c.split('-')[1])-1)%20]['id'] for c in w['cases']]
    for r,order in enumerate(('ABDC','BCAD','CDBA','DACB')):
        for load in ((5,20) if r%2==0 else (20,5)):
            for v in order: add('main',v,load,r,[load]*(20//load))
    for v in 'ABCD':
        for load in (5,20): add('diagnostic',v,load,0,[load]*(20//load))
        add('meeting',v,20,0,[5,15,5],[0,5,None])
        add('backlog',v,20,0,[20,5],[0,5])
    save(HERE/'manifest-v2.json',dict(source_sha256=digest(old),materials_sha256=digest(HERE/'materials-v2.json'),plan_page='page_f58915439cc0819196716d75cd1ca159',blocks=blocks))
    (HERE/'manifest-v2.sha256').write_text(digest(HERE/'manifest-v2.json'),encoding='ascii')
if __name__=='__main__': generate()
