import json
p='source-registry.json'
d=json.load(open(p,encoding='utf-8'))
by={s['id']:s for s in d['sources']}
by['exec-video'].update({
 'category':'X',
 'verified':'环翠 70 页全开：67 页有 mp4；实测 mp4 时长 153 秒（2 分 33 秒），40 MB，是新闻片；龙湾 mp4 6.7 MB，同样非全程',
 'scale':'环翠 70 场（67 有视频）、龙湾约 40 场（按编号推算）',
 'transcript_basis':'n/a（视频为新闻片，非全程）',
 'gold_level':'L1（纪要仍在）',
 'use_for':[],
 'caveat':'已证伪：不是全程录像，不能做 ASR 长转写；仅纪要文本可作输出侧参考'
})
by['hearing-record'].update({
 'name':'区级重大行政决策听证笔录（逐字）',
 'example_url':'http://www.szft.gov.cn/attachment/1/1298/1298935/10598613.docx',
 'verified':'福田 2023-05-13：docx 200，7,340 字 / 136 段，含主持人/听证员/书记员/陈述人 1/参加人 8（姓名+单位）/完整发言轮次/速录机构',
 'scale':'深圳 10 区 + 市直，单区每年 2–5 场，三年约 50–150 场；广东全省 200+',
 'transcript_basis':'verbatim（速录）',
 'gold_level':'L1（同场听证报告，逐条采纳/不采纳）',
 'use_for':['长转写 → 官方归纳稿','意见召回','采纳结论准确率','发言人归属','不编造'],
 'caveat':'无责任人/期限；报告是“部分金标”（还含书面意见），多写但有据的条目不得判错'
})
by['hearing-report'].update({
 'name':'听证报告（官方归纳 + 逐条采纳）',
 'example_url':'https://www.baoan.gov.cn/attachment/1/1464/1464544/11410982.docx',
 'verified':'宝安 2024-07-02：docx 200，1,768 字，6 条意见 + 逐条“已采纳/不采纳”；福田 2023-05-13：HTML 200，5,754 字，3 条意见 + 听证组结论',
 'scale':'与笔录同量级',
 'transcript_basis':'n/a',
 'gold_level':'L1',
 'use_for':['官方金标：意见条目 + 采纳结论'],
 'caveat':'法定 15 个工作日内公布；但含书面/会前意见，不能当完整金标'
})
d['sources'].append({
 'id':'hearing-kit',
 'name':'听证四件套（公告 + 名单 + 笔录 + 报告）',
 'category':'H',
 'example_url':'https://www.szft.gov.cn/bmxx/qxmhjdbsc/tzgg/content/post_10598536.html',
 'verified':'同一场会四件全部打开：福田 2023-05-13（名单公告、笔录 docx、报告 HTML、公告）；宝安 2024-07-02（公告、名单公告、报告 docx 逐条采纳）',
 'scale':'深圳三年约 50–150 场；广东 200+',
 'transcript_basis':'verbatim',
 'gold_level':'L1（官方报告）',
 'leakage':False,
 'license':'政府信息公开；含个人信息，内部评测可用，不得原样再分发',
 'use_for':['S3 主评测集：逐字记录 + 官方纪要'],
 'caveat':'听证会不是常务会；无责任人/期限'
})
json.dump(d,open(p,'w',encoding='utf-8'),ensure_ascii=False,indent=2)
print('sources',len(d['sources']))
