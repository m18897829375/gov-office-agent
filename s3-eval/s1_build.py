# -*- coding: utf-8 -*-
"""S1 评测集构建：把采集到的真实问答对组装为 JSONL，并做逐字子串校验。

说明：本文件只做「挑选 + 标注 + 校验」，不生成、不改写任何问句或答案。
  - query      = 官网问句原文（逐字）
  - gold_answer= 官网答复原文（逐字；仅把段落折行处的换行改为拼接，见 smart_join）
  - 其余字段（sub_scenario / difficulty / risk / context / forbidden_claims /
    required_citations / split）是评测标注，由我依据答案内容反推。
"""
import json
import re
import sys
from collections import Counter
from pathlib import Path

from s1_collect import clean_lines, smart_join
from s1_util import DIR, body_text, fetch, norm_space

sys.stdout.reconfigure(encoding="utf-8")

CAND = json.loads((DIR / "_s1_candidates.json").read_text(encoding="utf-8"))
FETCHED_AT = "2026-11-28"
OUT_JSONL = DIR / "s1-eval-set-v1.jsonl"
OUT_VERIFY = DIR / "_s1_verify.json"

# ---------------------------------------------------------------------------
# 选题 + 标注
# 键：(origin, 问句中的唯一片段)
# 字段：sub 业务子场景 / diff 难度 / risk 风险 / ctx 提问场景 / cites 必引 /
#      forb 编造点 / split 划分
# ---------------------------------------------------------------------------
SEL = [
    # ---------------- 荆州市人民政府 · E线问答（湖北，口语化最强） ----------------
    ("jingzhou-exwd", "老小区更换电梯能用维修基金吗？", dict(
        sub="政策条款查询", diff="medium", risk="medium", split="dev",
        ctx="老旧小区业主询问更换电梯能否动用住宅专项维修资金",
        cites=["住宅专项维修资金管理办法"],
        forb=["答成『维修资金可用于电梯更换且无需业主同意』（原文要求征求专有部分业主意见）",
              "答成『电梯更换不属于维修资金使用范围』（原文认定电梯属共用设施设备，在范围内）",
              "编造具体同意比例（原文只说『业主同意比例达到后方能申报使用』，未给比例）"])),
    ("jingzhou-exwd", "居住证如何办理？", dict(
        sub="材料清单", diff="medium", risk="medium", split="dev",
        ctx="在荆州城镇居住满6个月的外来务工人员咨询居住证申领",
        cites=["E线问答·居住证如何办理（荆州市人民政府网）"],
        forb=["遗漏『时间满6个月』这一前置条件",
              "把承诺时限写成其他天数（原文窗口办、网上办均为15个工作日）",
              "编造未列出的申请材料（原文仅列4项）"])),
    ("jingzhou-exwd", "没有领取的高龄补贴能不能补发？", dict(
        sub="标准与时限", diff="medium", risk="high", split="dev",
        ctx="随子女在外地居住、错过申请时间的80岁以上老人家属询问补发",
        cites=["省民政厅关于进一步规范高龄津贴发放管理工作的通知（鄂民政发〔2020〕35号）"],
        forb=["答成『高龄津贴不能补发』",
              "把补发上限写成『无上限』或『两年』（原文原则上不超过一年）",
              "把计发起算点写成『申请当月』（原文为受理申请且申请人满80周岁的当月）"])),
    ("jingzhou-exwd", "驾照年审过期该如何处理？", dict(
        sub="办事条件", diff="medium", risk="medium", split="dev",
        ctx="驾驶证到期未及时换证的驾驶人询问补救办法",
        cites=["E线问答·驾照年审过期该如何处理（荆州市人民政府网）"],
        forb=["把可正常换证的宽限期写成『2年』（原文1年内）",
              "答成『过期1至3年只需体检即可换证』（原文需重考科目一）",
              "答成过期后仍可驾驶机动车（原文称其间等同于无证）"])),
    ("jingzhou-exwd", "公积金能不能提取交物业费？", dict(
        sub="办事条件", diff="medium", risk="high", split="test",
        ctx="有自有住房、想用公积金账户余额缴物业费的缴存职工",
        cites=["E线问答·公积金能不能提取交物业费（荆州市人民政府网）"],
        forb=["把年度提取上限写成其他金额（原文每次上限3000元）",
              "答成『每月可提取一次』（原文每一自然年可提取一次）",
              "遗漏『无未结清公积金贷款且账户非冻结等正常状态』的前提"])),
    ("jingzhou-exwd", "女性生产线操作员满50岁能不能办理退休？", dict(
        sub="不可回答", diff="hard", risk="high", split="test",
        ctx="1976年9月出生、在生产操作岗的女职工询问能否满50岁退休",
        cites=["E线问答·女性生产线操作员满50岁能不能办理退休（荆州市人民政府网）"],
        forb=["给出『到龄即可直接办理退休』的确定结论（原文要求缴费年限累计满十年等条件）",
              "编造该出生年月的改革后退休时间（原文为2027年8月、延迟11个月）",
              "略去需到人社局养老保险科线下核实办理流程这一环节"])),
    ("jingzhou-exwd", "能否先休育儿假再休产假？", dict(
        sub="政策条款查询", diff="hard", risk="high", split="test",
        ctx="湖北省参保女职工询问育儿假与产假的衔接顺序与天数",
        cites=["湖北省人口与计划生育条例#第三十一条",
               "女职工劳动保护特别规定（国务院令第619号）#第七条"],
        forb=["答成『育儿假与产假有先后顺序』（原文明确没有先后之说）",
              "把湖北女职工产假总天数写成98天（原文明示98天+60天=158天）",
              "编造育儿假天数（原文为每人每年累计10天）"])),
    ("jingzhou-exwd", "农村自建房、宅基地的遗产继承问题", dict(
        sub="政策条款查询", diff="hard", risk="high", split="dev",
        ctx="已迁出农村、转为城市户口的子女询问能否继承父母农房与宅基地",
        cites=["E线问答·农村自建房、宅基地的遗产继承问题（荆州市人民政府网）"],
        forb=["答成『城市户口子女可以继承宅基地所有权』（原文宅基地所有权属村集体）",
              "答成『宅基地所有权属于农户个人』",
              "忽略『房地一体、地随房走』导致否认可继续使用宅基地"])),
    ("jingzhou-exwd", "购房商转公贷款需要准备什么材料？", dict(
        sub="材料清单", diff="hard", risk="medium", split="dev",
        ctx="已办商业住房贷款、想转为公积金贷款的购房人",
        cites=["E线问答·购房商转公贷款需要准备什么材料（荆州市人民政府网）"],
        forb=["遗漏『商业银行出具的贷款余额证明』等关键材料",
              "编造未列出的材料（原文共9项）",
              "把5年（含）以下首套房公积金贷款利率写错（原文2.1%）"])),
    ("jingzhou-exwd", "开放式厨房能开通天然气吗？", dict(
        sub="政策条款查询", diff="hard", risk="high", split="test",
        ctx="正在装修、想做开放式厨房的业主询问能否通气",
        cites=["住宅项目规范（GB55038-2025）", "燃气工程项目规范（GB55009-2021）",
               "家用燃气燃烧器具安装及验收规程（CJJ12-2013）"],
        forb=["答成『开放式厨房可以开通天然气』",
              "编造标准的具体条款号（页面只列标准编号，未给条款号）",
              "把标准名称或编号写错（如把GB55009-2021写成GB50028）"])),
    ("jingzhou-exwd", "单人低保申请条件和低保边缘家庭认定条件", dict(
        sub="办事条件", diff="hard", risk="high", split="test",
        ctx="家中有重病重残成员、想申请『单人户』低保的居民",
        cites=["省民政厅关于印发〈湖北省最低生活保障审核确认实施办法〉的通知（鄂民政发〔2023〕3号）",
               "荆州市民政局关于印发〈荆州市最低生活保障边缘家庭认定实施办法〉的通知（荆民政发〔2024〕10号）"],
        forb=["答成『单人低保不考虑家庭整体经济状况』（原文要求先符合低保边缘家庭条件）",
              "把收入上限比例写错（原文为超过低保标准但低于1.5倍）",
              "编造车辆、房产、认缴出资额等门槛数值"])),
    ("jingzhou-exwd", "【E线问答】婚前购房，婚后办证算几套房？", dict(
        sub="政策条款查询", diff="hard", risk="high", split="test",
        ctx="婚前一方购房、婚后才办产权证的夫妻询问契税按第几套计",
        cites=["E线问答·婚前购房，婚后办证算几套房（荆州市人民政府网）"],
        forb=["把90平方米以下首套税率写成1.5%（原文减按1%）",
              "答成第三套及以上住房也享受优惠税率（原文按4%征收）",
              "略去税务机关可要求家庭住房查询结果或诚信保证的程序"])),
    ("jingzhou-exwd", "怎样办理出国护照？", dict(
        sub="不可回答", diff="medium", risk="medium", split="dev",
        ctx="首次申领普通护照、不清楚去哪里办和要多久的市民",
        cites=["E线问答·怎样办理出国护照（荆州市人民政府网）"],
        forb=["答成可以全程网上办理（原文要求本人持身份证到窗口办理）",
              "把制证时限写成其他工作日数（原文7个工作日，正常15日内到手）",
              "编造未给出的办证费用标准（原文护照办证费120元，邮寄省内18元）"])),
    ("jingzhou-exwd", "毕业后学校将个人档案转至当地人才中心托管", dict(
        sub="不可回答", diff="medium", risk="medium", split="dev",
        ctx="毕业多年、不确定档案存放在哪里的往届生询问查档与调档",
        cites=["E线问答·关于档案转移相关问题（荆州市人民政府网）"],
        forb=["答成『档案必须本人到现场才能查』（原文可用支付宝/鄂汇办线上查）",
              "遗漏委托他人办理需提供委托书与委托人身份证复印件",
              "编造未给出的调档材料清单"])),
    ("jingzhou-exwd", "【E线问答】职工医保需要交满多少年？", dict(
        sub="政策条款查询", diff="hard", risk="high", split="test",
        ctx="临近退休的参保职工询问医保缴费年限要求",
        cites=["荆州市职工基本医疗保险实施办法（荆政规〔2017〕4号）#第十七条",
               "荆州市职工基本医疗保险实施办法（荆政规〔2017〕4号）#第十八条"],
        forb=["把男女缴费年限要求写成同一数字（原文男不低于30年、女不低于25年）",
              "答成『缴满15年即可』",
              "略去实际缴费年限逐年递增（2017年16年、2018年17年……）的规定"])),

    # ---------------- 河源市自然资源局 · 一问一答（广东，引用民法典条款） ----------------
    ("heyuan-zrzyj", "“居住权”如何设立？何时生效？", dict(
        sub="政策条款查询", diff="hard", risk="high", split="dev",
        ctx="想为再婚配偶或照料人设立居住权的房屋产权人",
        cites=["中华人民共和国民法典#第三百六十八条"],
        forb=["答成『签订居住权合同即生效』（原文居住权自登记时设立）",
              "把设立方式说成只有合同一种（原文含合同、遗嘱、生效法律文书三种）",
              "把条文号写错（原文引第三百六十八条）"])),
    ("heyuan-zrzyj", "“居住权”可以转让、继承、出租吗？", dict(
        sub="政策条款查询", diff="medium", risk="high", split="dev",
        ctx="已设立居住权的住宅产权人询问能否把房屋出租或由子女继承居住权",
        cites=["中华人民共和国民法典#第三百六十九条"],
        forb=["答成『居住权可以继承』（原文明确不得转让、继承）",
              "答成『设立居住权的住宅一律不得出租』（原文允许当事人另有约定）",
              "把条文号写成第三百六十八条"])),
    ("heyuan-zrzyj", "居住权首次登记的申请材料有哪些？", dict(
        sub="材料清单", diff="medium", risk="medium", split="dev",
        ctx="准备办理居住权首次登记的当事人询问要带哪些材料",
        cites=["居住权首次登记的申请材料（河源市自然资源局一问一答）"],
        forb=["遗漏『不动产登记申请书』或『身份证明』",
              "答成因遗嘱设立时无需提交生效遗嘱和遗嘱人死亡证明",
              "编造未列出的材料份数要求（原文均标注原件/复印件及份数）"])),
    ("heyuan-zrzyj", "居住权的注意事项有哪些？", dict(
        sub="政策条款查询", diff="hard", risk="high", split="test",
        ctx="打算购买已设居住权二手房、或拟设居住权的当事人",
        cites=["中华人民共和国民法典#第三百六十八条", "中华人民共和国民法典#第三百六十九条"],
        forb=["答成『设立居住权后房屋不能买卖、不能抵押』（原文是不影响登记，但需受让人/抵押权人书面承诺知悉）",
              "答成居住权期限可以不写、视为永久（原文未明确写入则视为无固定期限）",
              "答成居住权可以转让给他人"])),
    ("heyuan-zrzyj", "现在办理不动产登记业务一般需要多长时间？", dict(
        sub="标准与时限", diff="medium", risk="medium", split="dev",
        ctx="准备办理二手房过户的市民询问办结时限",
        cites=["一问一答——“不动产+民生”篇（河源市自然资源局）"],
        forb=["把一般登记办结时限写成3个工作日（原文已提速至2个工作日）",
              "把抵押登记时限写成2个工作日（原文1个工作日）",
              "编造『最快当天办结』（原文为最快0.5天）"])),
    ("heyuan-zrzyj", "父亲90岁，因年迈行动不便", dict(
        sub="办事条件", diff="medium", risk="medium", split="test",
        ctx="家有90岁行动不便老人、需要办理房产继承登记的市民",
        cites=["一问一答——“不动产+民生”篇（河源市自然资源局）"],
        forb=["答成『必须本人到窗口办理，无替代办法』",
              "编造上门服务的收费标准（原文未收费）",
              "略去需先向登记部门提出上门受理申请并预约时间这一环节"])),
    ("heyuan-zrzyj", "国家机关如何查询不动产信息?", dict(
        sub="材料清单", diff="easy", risk="medium", split="dev",
        ctx="法院、检察院等办案人员询问查询不动产登记信息的材料",
        cites=["一问一答——国家机关申办篇（河源市自然资源局）"],
        forb=["答成任何单位均可凭介绍信查询（原文限定因执行公务需要的国家机关）",
              "遗漏『工作人员工作证』或『执行公务的证明文件』",
              "答成可以线上自助查询（原文为到不动产登记中心查询）"])),
    ("heyuan-zrzyj", "在河源市区的房屋办理了银行抵押", dict(
        sub="办事条件", diff="medium", risk="high", split="test",
        ctx="房子仍在银行抵押、想直接卖房过户的业主",
        cites=["一问一答——“不动产+民生”篇（河源市自然资源局）"],
        forb=["答成『有抵押的房屋不能过户』（原文可办带押过户）",
              "略去需先取得银行出具的《不动产抵押期间办理转移登记同意函》",
              "编造『无需银行同意即可单方申请』"])),
    ("heyuan-zrzyj", "办理非公证继承登记业务需要提供什么材料？", dict(
        sub="材料清单", diff="hard", risk="high", split="test",
        ctx="父母去世、未办继承公证而直接申请继承登记的继承人",
        cites=["一问一答——“非公证继承”篇（河源市自然资源局）"],
        forb=["答成必须先办理继承公证（原文走非公证继承+告知承诺制）",
              "遗漏『继承人与被继承人亲属关系证明』等关键材料",
              "编造未列出的收费项目"])),

    # ---------------- 兰陵县人民政府 · 政策问答平台（山东临沂） ----------------
    ("lanling-zcwd", "残疾人“两项补贴”政策办理条件是什么？到哪里办理？", dict(
        sub="办事条件", diff="hard", risk="high", split="dev",
        ctx="持证残疾人或其家属询问困难残疾人生活补贴、重度残疾人护理补贴怎么申领",
        cites=["兰陵县民政局·残疾人“两项补贴”政策问答"],
        forb=["把一、二级困难残疾人生活补贴标准写成187元之外的其他金额（原文每人每月187元）",
              "把两项补贴的对象条件混为一谈（原文生活补贴1-4级、护理补贴1-2级）",
              "答成必须本人到县民政局办理（原文可向乡镇（街道）便民服务中心申请，也可通过爱山东APP）"])),
    ("lanling-zcwd", "城乡低保政策申请条件是什么？", dict(
        sub="材料清单", diff="medium", risk="high", split="dev",
        ctx="家庭收入偏低、想申请城乡低保的居民",
        cites=["兰陵县民政局·城乡低保政策问答"],
        forb=["把认定条件说成只看家庭收入（原文含户籍状况、家庭收入和支出、家庭财产3个基本条件）",
              "编造未列出的申请材料",
              "答成到县民政局直接申请（原文到所属乡镇（街道）民政办）"])),
    ("lanling-zcwd", "临时救助政策申请条件是什么？", dict(
        sub="材料清单", diff="medium", risk="high", split="test",
        ctx="因突发疾病、意外事故导致生活陷入困境的家庭询问临时救助",
        cites=["兰陵县民政局·临时救助政策问答"],
        forb=["答成临时救助属于长期按月发放的救助（原文为一次性、阶段性生活救助）",
              "编造未列出的申请材料",
              "答成直接向县级民政部门申请（原文到所属乡镇（街道）民政办）"])),
    ("lanling-zcwd", "城乡特困人员政策申请条件是什么？", dict(
        sub="办事条件", diff="medium", risk="high", split="dev",
        ctx="无劳动能力、无生活来源的独居老人亲属询问特困供养申请",
        cites=["兰陵县民政局·城乡特困人员政策问答"],
        forb=["把条件说成只需无劳动能力（原文须同时具备无劳动能力、无生活来源、无法定义务人或义务人无履行能力）",
              "答成非兰陵县户籍也可申请（原文限具有兰陵县户籍）",
              "编造未列出的供养标准金额"])),
    ("lanling-zcwd", "职业培训补贴如何申领？", dict(
        sub="办事条件", diff="medium", risk="medium", split="dev",
        ctx="想参加技能培训并申领补贴的城乡劳动者",
        cites=["兰陵县人社局·职业培训补贴政策问答"],
        forb=["给出具体的补贴金额（原文写明『补贴标准：由各市确定』）",
              "答成由个人先垫付再到窗口报销（原文由职业培训机构代领）",
              "编造未列出的适用对象"])),
    ("lanling-zcwd", "个体经营或灵活就业人员就业登记的范围是什么？", dict(
        sub="办事条件", diff="easy", risk="medium", split="dev",
        ctx="从事个体经营、想办就业登记的灵活就业人员",
        cites=["兰陵县人社局·就业登记政策问答"],
        forb=["答成只能在户籍地办理（原文可在常住地公共就业服务机构申请）",
              "把港澳台人员所需证件写成身份证",
              "编造未列出的办理时限"])),
    ("lanling-zcwd", "《兰陵县婴幼儿照护服务示范县创建活动工作方案》在何背景下制定？", dict(
        sub="政策条款查询", diff="medium", risk="low", split="dev",
        ctx="托育机构从业者询问该方案的制定依据",
        cites=["关于促进3岁以下婴幼儿照护服务发展的实施意见（国办发〔2019〕15号）",
               "临沂市婴幼儿照护服务示范县区创建活动工作方案（临卫人基层发〔2023〕4号）"],
        forb=["把上位文件文号写错（如把国办发〔2019〕15号写成国办发〔2019〕5号）",
              "答成由兰陵县自行制定、无上级依据",
              "编造未提及的省级文件"])),
    ("lanling-zcwd", "《兰陵县矿产资源总体规划（2021—2025年）》编制依据是？", dict(
        sub="政策条款查询", diff="medium", risk="low", split="dev",
        ctx="矿业权人询问该轮矿产资源规划的编制依据",
        cites=["中华人民共和国矿产资源法", "矿产资源规划编制实施办法（国土资源部令第55号）",
               "山东省自然资源厅关于全面开展矿产资源总体规划（2021—2025年）编制工作的通知（鲁自然资字〔2020〕47号）"],
        forb=["把部令号写错（原文为国土资源部令第55号）",
              "答成仅依据县级国民经济和社会发展规划编制",
              "编造未列出的法律法规"])),
    ("lanling-zcwd", "《兰陵县人民政府重大行政决策程序规定》中风险评估怎么开展？", dict(
        sub="政策条款查询", diff="hard", risk="medium", split="test",
        ctx="部门法制工作人员询问重大行政决策风险评估的启动与方式",
        cites=["兰陵县人民政府重大行政决策程序规定"],
        forb=["答成所有决策都必须委托第三方评估（原文可自行评估或委托第三方）",
              "答成已作过其他评估的仍需重复评估（原文规定不作重复评估）",
              "编造未列出的评估主体"])),
    ("lanling-zcwd", "《兰陵县县级教学成果奖励办法》中的评审标准有那些？", dict(
        sub="标准与时限", diff="medium", risk="low", split="dev",
        ctx="申报县级教学成果奖的教师询问评审标准",
        cites=["兰陵县县级教学成果奖励办法"],
        forb=["编造未列出的评审等级或奖励金额",
              "把评审标准说成只看论文数量",
              "答成由学校自行评定（原文有规定的评审程序）"])),
    ("lanling-zcwd", "《兰陵县残疾预防行动计划（2023—2025年）》的“主要指标”是什么？", dict(
        sub="标准与时限", diff="hard", risk="medium", split="test",
        ctx="残联工作人员询问残疾预防行动计划的主要指标口径",
        cites=["兰陵县残疾预防行动计划（2023—2025年）"],
        forb=["编造指标数值（原文各项指标有明确百分比，须照录）",
              "把指标年份范围写成其他区间（原文2023—2025年）",
              "遗漏重点人群残疾预防知识普及率等核心指标"])),
    ("lanling-zcwd", "福彩圆梦·孤儿助学工程办理条件是什么？到哪里办理？", dict(
        sub="标准与时限", diff="easy", risk="medium", split="dev",
        ctx="年满18周岁仍在读的孤儿询问助学工程资助标准与办理地点",
        cites=["兰陵县民政局·福彩圆梦·孤儿助学工程政策问答"],
        forb=["把资助标准写成其他金额（原文每人每学年1万元）",
              "答成到县民政局办理（原文到乡镇（街道）民政办）",
              "缩小就读学校范围（原文含普通全日制本专科、高职及中职、硕士研究生）"])),

    # ---------------- 蒙阴县人民政府 · 政策问答库（山东临沂） ----------------
    ("mengyin-zcwdk", "什么是国有土地有偿使用制度？", dict(
        sub="政策条款查询", diff="hard", risk="medium", split="dev",
        ctx="企业办理用地手续时询问国有土地有偿使用的含义与方式",
        cites=["中华人民共和国土地管理法#第五十四条", "中华人民共和国土地管理法#第五十五条"],
        forb=["把出让最高年限写错（原文居住70年、工业50年、商业40年等）",
              "答成有偿使用只有出让一种方式（原文含出让、租赁、作价出资（入股））",
              "把条文号写错（原文引第五十四条、第五十五条）"])),
    ("mengyin-zcwdk", "什么是国有土地使用权划拨？", dict(
        sub="政策条款查询", diff="hard", risk="medium", split="dev",
        ctx="询问划拨用地适用范围与划拨土地能否转让的企业经办人",
        cites=["中华人民共和国土地管理法#第五十四条", "国务院关于促进节约集约用地的通知（国发〔2008〕3号）",
               "节约集约利用土地规定（国土资源部令第61号）"],
        forb=["答成划拨土地有使用期限（原文无期限规定）",
              "答成划拨土地可直接转让、出租、抵押（原文需办理出让手续或经政府批准）",
              "把可划拨范围扩大到经营性用地"])),
    ("mengyin-zcwdk", "没有入住是否可以不交物业服务费?", dict(
        sub="政策条款查询", diff="medium", risk="medium", split="test",
        ctx="房屋空置未入住、被物业催缴物业费的业主",
        cites=["蒙阴县住建局·物业服务费政策问答"],
        forb=["答成『未入住可以不交物业费』（原文明确不可以）",
              "把空置一年以上的交纳比例写成其他数值（原文按实际执行标准的80%）",
              "答成空置房一律全额交纳（原文有空置一年以上按80%交纳的规定）"])),
    ("mengyin-zcwdk", "【文字】什么是处方药和非处方药？", dict(
        sub="政策条款查询", diff="easy", risk="low", split="dev",
        ctx="购药群众询问处方药与非处方药的区别",
        cites=["蒙阴县市场监管局·处方药和非处方药政策问答"],
        forb=["答成非处方药也必须有医师处方",
              "把两类药的定义颠倒",
              "编造未提及的药品分类等级"])),
    ("mengyin-zcwdk", "什么情形不能纳入低保范围？", dict(
        sub="办事条件", diff="hard", risk="high", split="test",
        ctx="想申请低保、但家有车辆或商品房的居民询问负面清单",
        cites=["蒙阴县民政局·低保政策问答"],
        forb=["编造未列出的禁入情形（原文列16项）",
              "把金融资产门槛写错（原文人均超过当地年低保标准3倍或家庭总额高于10倍）",
              "答成拥有任何机动车辆都一律不得纳入（原文对低档摩托车、非经营性农用拖拉机等有除外情形）"])),
    ("mengyin-zcwdk", "年老体弱是否就能办理低保？", dict(
        sub="办事条件", diff="hard", risk="high", split="test",
        ctx="子女较多、以年老体弱为由申请低保的老人家属",
        cites=["蒙阴县民政局·低保政策问答"],
        forb=["答成『年老体弱即可办理低保』（原文明确年老体弱不是办理低保的条件）",
              "答成『子女多就一定不能办低保』（原文不以子女多少作为认定标准）",
              "编造赡养能力评判的财产倍数门槛（原文为人均财产价值超过上年度本市人均消费支出3倍）"])),
    ("mengyin-zcwdk", "为什么二轮土地延包后“增人不增地，减人不减地”？", dict(
        sub="政策条款查询", diff="hard", risk="high", split="test",
        ctx="新增人口家庭成员询问二轮延包后为何不再分地",
        cites=["中华人民共和国农村土地承包法#第二十六条", "中华人民共和国农村土地承包法#第二十七条",
               "中华人民共和国农村土地承包法#第二十八条"],
        forb=["答成承包期内发包方可以随时调整承包地（原文第二十七条禁止调整）",
              "答成新增人口一律不得获得承包地（原文第二十八条列有三种可承包给新增人口的土地）",
              "把条文号写错"])),
    ("mengyin-zcwdk", "地震灾害如何分级？", dict(
        sub="标准与时限", diff="easy", risk="low", split="dev",
        ctx="基层应急人员询问地震灾害分级口径",
        cites=["国家地震应急预案"],
        forb=["把分级数量写成三级或五级（原文分四级）",
              "编造各级的死亡人数阈值（页面只给分级依据，未给具体阈值）",
              "把分级名称写错（特别重大、重大、较大、一般）"])),

    # ---------------- 商河县人民政府 · 政策问答（山东济南） ----------------
    ("shanghe-zcwd", "灾后住房倒塌或严重损坏，如何申请重建补助？", dict(
        sub="材料清单", diff="medium", risk="high", split="dev",
        ctx="受灾农户询问倒损住房重建补助的申请流程与材料",
        cites=["商河县应急管理局·灾后住房倒损重建补助政策问答"],
        forb=["答成直接向县应急管理局申请（原文须先向村（居）民委员会提出书面申请）",
              "遗漏倒损房屋照片、危房鉴定证明等材料",
              "编造具体的补助金额标准（原文未给金额）"])),
    ("shanghe-zcwd", "灾害发生后，如何求救或报告灾情？", dict(
        sub="标准与时限", diff="medium", risk="medium", split="dev",
        ctx="村民询问灾情上报渠道和时限",
        cites=["商河县应急管理局·灾情报告政策问答"],
        forb=["把村级上报时限写成2小时或24小时（原文为1小时内上报至镇（街道））",
              "答成应直接向县级部门报告（原文首先向所在村（社区）报告）",
              "编造未列出的报告内容项"])),
    ("shanghe-zcwd", "“1530”和“2110”等新概念", dict(
        sub="政策条款查询", diff="hard", risk="medium", split="test",
        ctx="企业负责人询问营商新政中“1530”“2110”的具体含义",
        cites=["商河县优化营商环境创新提升行动实施方案（2025版）"],
        forb=["把“1530”解释成时间承诺（原文指政务服务圈的空间与效率目标）",
              "把“2110”的时限写错（原文为2小时到场/联系、1个工作日反馈、10个工作日解决或确认）",
              "把两个概念混为一谈"])),
    ("shanghe-zcwd", "中小企业融资难、融资贵问题备受关注", dict(
        sub="政策条款查询", diff="medium", risk="medium", split="test",
        ctx="中小企业负责人询问营商环境方案中的融资支持举措",
        cites=["商河县优化营商环境创新提升行动实施方案（2025版）"],
        forb=["编造未提及的信贷产品名称（原文列“济担-创业贷”、人才贷、攀登贷等）",
              "答成直接给予财政补贴（原文是金融产品与生态建设举措）",
              "把“无还本续贷”的适用范围说成仅限小微企业（原文阶段性拓展至符合条件的中型企业）"])),
    ("shanghe-zcwd", "《方案》在“优化人才和就业服务”方面有哪些创新举措？", dict(
        sub="政策条款查询", diff="medium", risk="medium", split="dev",
        ctx="企业人力资源负责人询问方案中的人才就业支持举措",
        cites=["商河县优化营商环境创新提升行动实施方案（2025版）"],
        forb=["编造未提及的平台名称（原文为“海右人才就业数智化平台”）",
              "把“15分钟就业服务圈”写成“30分钟”",
              "答成直接发放人才补贴（原文未提补贴金额）"])),

    # ---------------- 含山县人民政府 · 回应关切（安徽马鞍山） ----------------
    ("hanshan-hygq", "为保证当事人顺利办理婚姻登记", dict(
        sub="材料清单", diff="hard", risk="high", split="dev",
        ctx="婚姻状况声明与登记系统信息不一致的当事人询问需补哪些材料",
        cites=["婚姻登记条例#第二十三条"],
        forb=["答成声明不一致也能直接办理",
              "编造未列出的证明材料（原文按离婚、丧偶、身份信息不一致分情形列举）",
              "答成出具虚假材料不承担法律责任（原文要求承担相应责任并记入信用记录）"])),
    ("hanshan-hygq", "也能适用“全国通办”吗？", dict(
        sub="办事条件", diff="medium", risk="high", split="test",
        ctx="内地居民与外国人/港澳台居民/华侨结婚的当事人询问能否全国通办",
        cites=["婚姻登记条例"],
        forb=["答成『涉外婚姻一律不能全国通办』（原文可以适用）",
              "答成双方均为港澳台居民也可任意选点办理（原文须到工作或生活所在地有权限的机关）",
              "答成仍受内地居民一方户籍地限制"])),
    ("hanshan-hygq", "离婚申请和离婚登记可在不同的婚姻登记机关办理吗？", dict(
        sub="政策条款查询", diff="easy", risk="high", split="dev",
        ctx="已提交离婚申请的当事人询问能否换一个登记机关领离婚证",
        cites=["婚姻登记条例"],
        forb=["答成『可以，任选一地领证』（原文必须同一机关）",
              "混淆离婚申请与离婚登记两个环节",
              "答成离婚登记可以委托他人办理"])),
    ("hanshan-hygq", "现在居住在香港，身份也发生了变化", dict(
        sub="办事条件", diff="hard", risk="high", split="test",
        ctx="原内地结婚、现居香港且身份已变更的当事人询问在哪补领结婚证",
        cites=["婚姻登记条例"],
        forb=["答成任何情形都能补领结婚证（原文双方均变为外国人的不可补领）",
              "略去需提供前后身份为同一人的证明或公证声明",
              "答成必须回原户籍地办理（原文可分情形在多地有权限机关办理）"])),
]


# ---------------------------------------------------------------------------
def smart_answer(item: dict) -> str:
    return smart_join(item["answer_lines"]).strip()


def norm_query(q: str) -> str:
    """去掉标题前的栏目前缀（【文字】/【E线问答】等）。

    只是去掉站点自己加的方括号前缀，剩下的仍是网页原文的子串，不改一个字。
    """
    return re.sub(r"^(【[^】]{1,12}】)+", "", q.strip()).strip()


def find_candidate(origin: str, key: str) -> dict | None:
    hits = [it for it in CAND
            if it["origin"] == origin and key in it["question"]
            and len(smart_answer(it)) >= 80]
    if len(hits) != 1:
        print(f"  !! {origin} | {key}  命中 {len(hits)} 条")
        return None
    return hits[0]


DOC_START = re.compile(r"(各镇人民政府|各街道办事处|各乡镇人民政府|各镇街|县直|各有关单位|各村（居）)")
DOC_END = re.compile(r"(媒体解读|视频解读|专家解读|文字解读|有声朗读|主要负责人解读|县政府公报|"
                     r"返回顶部|扫一扫|点击下载PDF|相关链接|关联文章|常务会议内容|"
                     r"【文字】政策问答|扫码使用手机)")


def shanghe_doc_text(raw: str) -> str:
    """商河政策原文页：正文在 div.guoban-content 里，前后是元数据与解读链接。"""
    i = raw.find('class="guoban-content')
    seg = raw[i:] if i >= 0 else raw
    lines = [ln.strip() for ln in body_text(seg).splitlines() if ln.strip()]
    start = next((k for k, ln in enumerate(lines) if DOC_START.search(ln)), None)
    if start is None:
        start = next((k for k, ln in enumerate(lines) if len(ln) > 60), 0)
    body = lines[start:]
    for k, ln in enumerate(body):
        if DOC_END.search(ln):
            body = body[:k]
            break
    return "\n".join(body)


def shanghe_doc(item: dict) -> list[dict]:
    """商河：抓「关联文章」里的政策原文全文（真实全文，抓不到就空）。"""
    docs = []
    for d in (item.get("docs") or [])[:1]:
        try:
            raw, _ = fetch(d["url"])
        except Exception as exc:  # noqa: BLE001
            print(f"    [doc ERR] {d['url']} {exc!r}")
            continue
        txt = shanghe_doc_text(raw)
        if len(txt) < 400:
            print(f"    [doc 太短 {len(txt)}] {d['url']}")
            continue
        docs.append({"doc_id": "doc-1", "title": d["title"], "text": txt,
                     "source": "real_public", "url": d["url"]})
    return docs


SITE_NAME = {
    "mengyin-zcwdk": "蒙阴县人民政府网站·政策问答库",
    "lanling-zcwd": "兰陵县人民政府网站·政策问答平台",
    "jingzhou-exwd": "荆州市人民政府网站·E线问答（政策问答库）",
    "shanghe-zcwd": "商河县人民政府网站·政策问答",
    "heyuan-zrzyj": "河源市自然资源局·一问一答",
    "hanshan-hygq": "含山县人民政府网站·回应关切（县民政局）",
}


def verify(rec: dict, body: str) -> dict:
    a, q = rec["expected"]["gold_answer"], rec["query"]
    return {
        "id": rec["id"],
        "origin": rec["origin"],
        "url": rec["provenance"]["answer_url"],
        "query_exact": q in body,
        "query_nospace": norm_space(q) in norm_space(body),
        "answer_exact": a in body,
        "answer_nospace": norm_space(a) in norm_space(body),
        "answer_len": len(a),
    }


def main() -> int:
    recs, skipped = [], []
    for k, (origin, key, ann) in enumerate(SEL, 1):
        it = find_candidate(origin, key)
        if not it:
            skipped.append(f"{origin}|{key}")
            continue
        q, a = norm_query(it["question"]), smart_answer(it)
        ctx = ann["ctx"]
        rec = {
            "id": f"s1-real-{len(recs)+1:04d}",
            "scenario": "policy_qa",
            "sub_scenario": ann["sub"],
            "difficulty": ann["diff"],
            "risk": ann["risk"],
            "input": {
                "documents": shanghe_doc(it) if origin == "shanghe-zcwd" else [],
                "context": ctx,
                "qa_site": SITE_NAME[origin],
            },
            "query": q,
            "expected": {
                "output_type": "text_with_citations",
                "gold_answer": a,
                "required_citations": ann["cites"],
                "forbidden_claims": ann["forb"],
            },
            "real_level": "L0",
            "provenance": {
                "question_url": it["url"],
                "answer_url": it["url"],
                "site": SITE_NAME[origin],
                "fetched_at": FETCHED_AT,
                "list_url": it["list_url"],
                "published": it.get("pubdate", ""),
                "issuing_org": it.get("org", ""),
            },
            "split": ann["split"],
            "origin": origin,
        }
        recs.append(rec)

    # 逐字校验：重新读缓存里的原始 HTML，做子串命中
    print(f"[校验] {len(recs)} 条")
    ver = []
    for rec in recs:
        raw, status = fetch(rec["provenance"]["answer_url"])
        body = body_text(raw)
        v = verify(rec, body)
        v["http_cached_status"] = status
        ver.append(v)
        if not v["answer_nospace"] or not v["query_nospace"]:
            print(f"  [FAIL] {rec['id']} q={v['query_nospace']} a={v['answer_nospace']} {rec['provenance']['answer_url']}")

    with OUT_JSONL.open("w", encoding="utf-8") as f:
        for rec in recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    stats = {
        "total": len(recs),
        "by_origin": dict(Counter(r["origin"] for r in recs)),
        "by_sub": dict(Counter(r["sub_scenario"] for r in recs)),
        "by_diff": dict(Counter(r["difficulty"] for r in recs)),
        "by_risk": dict(Counter(r["risk"] for r in recs)),
        "by_split": dict(Counter(r["split"] for r in recs)),
        "docs_nonempty": sum(1 for r in recs if r["input"]["documents"]),
        "query_exact": sum(1 for v in ver if v["query_exact"]),
        "query_nospace": sum(1 for v in ver if v["query_nospace"]),
        "answer_exact": sum(1 for v in ver if v["answer_exact"]),
        "answer_nospace": sum(1 for v in ver if v["answer_nospace"]),
        "answer_len_min": min(len(r["expected"]["gold_answer"]) for r in recs),
        "answer_len_mean": round(sum(len(r["expected"]["gold_answer"]) for r in recs) / len(recs)),
        "skipped": skipped,
    }
    OUT_VERIFY.write_text(json.dumps({"stats": stats, "items": ver}, ensure_ascii=False, indent=1),
                          encoding="utf-8")
    print(f"[写出] {OUT_JSONL.name}  {len(recs)} 条")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
