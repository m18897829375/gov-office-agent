p='S3-DATA-LANDSCAPE-2026-12-02.md'
s=open(p,encoding='utf-8').read()
reps=[
('| W1 | M 轨采样 10 场（环翠 2021–2024），跑通 ASR→对齐→评分 | `m-track/` 10 条 | 40 |',
 '| W1 | H 轨抓 30 场听证四件套（深圳 6 区），配对 + 抽检 | `h-track/` 30 条 | 40 |'),
('| 会议视频 | 公开视频可下载转写；人脸/声音属个人信息，**转写稿内部留存，不对外发布** |',
 '| 听证笔录/报告 | 含真实姓名与工作单位，属个人信息；内部评测可用，**不得原样公开再分发** |'),
('| 常务会视频+纪要（环翠） | http://www.huancui.gov.cn/ztCwhyWebList?id=120 | 200，含 mp4 直链 |',
 '| 常务会视频+纪要（环翠） | http://www.huancui.gov.cn/ztCwhyWebList?id=120 | 200，mp4 **时长 153 秒**，新闻片 |'),
('| 常务会视频+纪要（龙湾） | http://www.longwan.gov.cn/art/2025/3/10/art_1229495678_58983867.html | 200，含 video 标签 |',
 '| 常务会视频+纪要（龙湾） | http://www.longwan.gov.cn/art/2025/3/10/art_1229495678_58983867.html | 200，mp4 6.7 MB，非全程 |'),
]
for old,new in reps:
    assert s.count(old)==1, (old[:40], s.count(old))
    s=s.replace(old,new)
anchor='| 常务会视频+纪要（龙湾） | http://www.longwan.gov.cn/art/2025/3/10/art_1229495678_58983867.html | 200，mp4 6.7 MB，非全程 |'
extra='''
| **听证笔录（福田，逐字）** | http://www.szft.gov.cn/attachment/1/1298/1298935/10598613.docx | 200，docx，**7,340 字 / 136 段 / 速录** |
| **听证报告（福田）** | https://www.szft.gov.cn/bmxx/qxmhjdbsc/tzgg/content/post_10598536.html | 200，5,754 字，3 条意见 + 听证组结论 |
| **听证报告（宝安，逐条采纳）** | https://www.baoan.gov.cn/attachment/1/1464/1464544/11410982.docx | 200，1,768 字，**6 条意见 + 逐条已采纳/不采纳** |
| 听证报告公告（宝安） | http://baoan.gov.cn/xxgk/fzba/zdjc/jcygk/tzsx/content/post_11411920.html | 200，公告 + 附件 |
| 听证笔录（深圳民政） | https://www.sz.gov.cn/attachment/1/1386/1386022/11017460.pdf | 检索命中，PDF，未逐页核 |
| 听证笔录+报告（宝安民政 2026） | https://www.baoan.gov.cn/attachment/1/1731/1731261/12892149.pdf | 检索命中，未下载 |
| 区级听证制度依据（龙岗司法） | http://www.lg.gov.cn/attachment/0/736/736853/8388048.pdf | 检索命中：明确“发布公告、公布名单、制作笔录、公布报告” |'''
assert s.count(anchor)==1
s=s.replace(anchor, anchor+extra)
old11='''1. **别再找"现成金标"了**——公开面不存在，制度上也不会存在。
2. **能买到的只有两种真实**：发布会/直播的"长而不断"和通稿/议定事项的"断而不长"；中间那段必须自己造。
3. **预算应该花在 30 场内部会议的双人标注上，不是花在买数据集上。** 30 场、约 150 人时，就能让"责任人/期限 ≥0.95"从一句口号变成一条可复算的数。'''
new11='''1. **官方纪要金标是有的，但只在听证会。** 深圳区级"公告 + 名单 + 笔录 + 报告"四件套齐全、法定公开、同一场会，这是目前唯一能公开复现的"逐字记录 → 官方归纳稿"配对。
2. **常务会走不通。** 公开的"会议视频"实测 153 秒，是新闻片；公开的纪要是 643 字通稿、0 责任人、2/70 有时限。拿它当标准答案，只能测"覆盖了多少"，测不了"责任人/期限"。
3. **预算分两笔**：H 轨 30 场约 40 人时（有官方金标，先跑通）；G 轨 30 场约 150 人时（唯一能签"责任人/期限 ≥0.95"）。两笔都比买数据集划算。'''
assert s.count(old11)==1
s=s.replace(old11,new11)
open(p,'w',encoding='utf-8').write(s)
print('ok')
