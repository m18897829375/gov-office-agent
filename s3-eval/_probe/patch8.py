p='S3-DATA-LANDSCAPE-2026-12-02.md'
L=open(p,encoding='utf-8').read().split('\n')
# 8. 执行计划
assert L[386].startswith('| W1 | M 轨'), L[386]
L[386]='| W1 | H 轨抓 30 场听证四件套（深圳 6 区），配对 + 抽检 | `h-track/` 30 条 | 40 |'
L[388]='| W3 | G 轨扩到 30 场；R2 补 30 条专题询问 | `g-track/` 30 条 | 60 |'
# 9. 合规
assert L[400].startswith('| 会议视频'), L[400]
L[400]='| 听证笔录/报告 | 含真实姓名与工作单位，属个人信息；内部评测可用，**不得原样公开再分发** |'
# 10. URL 表：替换环翠/龙湾两行，并追加听证四件套
assert L[419].startswith('| 常务会视频+纪要（环翠）'), L[419]
L[419]='| 常务会视频+纪要（环翠） | http://www.huancui.gov.cn/ztCwhyWebList?id=120 | 200，mp4 **时长 153 秒**，新闻片 |'
L[420]='| 常务会视频+纪要（龙湾） | http://www.longwan.gov.cn/art/2025/3/10/art_1229495678_58983867.html | 200，mp4 6.7 MB，非全程 |'
extra=[
 '| **听证笔录（福田，逐字）** | http://www.szft.gov.cn/attachment/1/1298/1298935/10598613.docx | 200，docx，**7,340 字 / 136 段 / 速录** |',
 '| **听证报告（福田）** | https://www.szft.gov.cn/bmxx/qxmhjdbsc/tzgg/content/post_10598536.html | 200，5,754 字，3 条意见 + 听证组结论 |',
 '| **听证报告（宝安，逐条采纳）** | https://www.baoan.gov.cn/attachment/1/1464/1464544/11410982.docx | 200，1,768 字，**6 条意见 + 逐条已采纳/不采纳** |',
 '| 听证报告公告（宝安） | http://baoan.gov.cn/xxgk/fzba/zdjc/jcygk/tzsx/content/post_11411920.html | 200，公告 + 附件 |',
 '| 听证笔录（深圳民政） | https://www.sz.gov.cn/attachment/1/1386/1386022/11017460.pdf | 检索命中，PDF，未逐页核 |',
 '| 听证笔录+报告（宝安民政 2026） | https://www.baoan.gov.cn/attachment/1/1731/1731261/12892149.pdf | 检索命中，未下载 |',
 '| 区级听证制度依据（龙岗司法） | http://www.lg.gov.cn/attachment/0/736/736853/8388048.pdf | 检索命中：明确“发布公告、公布名单、制作笔录、公布报告” |',
]
L[429:429]=extra
open(p,'w',encoding='utf-8').write('\n'.join(L))
print('ok',len(L))
