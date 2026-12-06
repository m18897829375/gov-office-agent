# WP10 待决 #2：候选打标规则的影响面（纯 CPU 估算）

- 生成：2026-11-30 22:03:47+0800
- 语料 71 篇（qa_page 45 / regulation 26，全部是已公开发布的政府网页）
- 样本：73 条 S1 query 的**预取**检索结果，四套 ACL 复用同一批原始结果

| 变体 | ACL 条数 | clerk/housing/internal 影响 | 其中丢光 | | admin/-/secret 影响 | 其中丢光 |
|---|---|---|---|---|---|---|
| V0-现状 | 5 | 7 条 | 2 条 | | 0 条 | 0 条 |
| V1-全量+部门 | 71 | 57 条 | 17 条 | | 0 条 | 0 条 |
| V2-全量+部门空 | 73 | 0 条 | 0 条 | | 0 条 | 0 条 |
| V3-只修夹具 | 2 | 0 条 | 0 条 | | 0 条 | 0 条 |

> 「影响」= 该 query 的预取结果里有文档被 ACL 丢掉；「丢光」= 一条都没剩。

## V0-现状

现状：5 条合成标注（3 条覆盖真实 doc_id）

**clerk/housing/internal**：影响 7 条（丢光 2 条），丢弃合计 13 条

| item | query | raw→kept | 丢弃（doc/规则） |
|---|---|---|---|
| s1-real-0015 | 职工医保需要交满多少年？ | 3→1 | reg-019/department_scope, reg-019/department_scope |
| s1-real-0029 | 职业培训补贴如何申领？ | 3→2 | reg-019/department_scope |
| s1-real-0030 | 个体经营或灵活就业人员就业登记的范围是什么？ | 3→2 | reg-019/department_scope |
| s1-real-0056 | 生育保险可以报销哪些费用？具体怎么保障? | 3→1 | reg-019/department_scope, reg-019/department_scope |
| s1-real-0063 | 企业职工到底多少岁可以退休？ | 3→2 | reg-019/department_scope |
| s1-real-0067 | 职工医保个人账户可以给家人使用吗？ | 3→0 | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope |
| s1-real-0069 | 办理企业职工养老保险退休需要满足什么条件？ | 3→0 | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope |

**admin/-/secret**：影响 0 条（丢光 0 条），丢弃合计 0 条

## V1-全量+部门

71 篇 public + 按标题猜部门（量化「公开页面也挂部门」的代价）

**clerk/housing/internal**：影响 57 条（丢光 17 条），丢弃合计 113 条

| item | query | raw→kept | 丢弃（doc/规则） |
|---|---|---|---|
| s1-real-0002 | 居住证如何办理？ | 3→0 | qa-002/department_scope, qa-016/department_scope, qa-016/department_scope |
| s1-real-0003 | 没有领取的高龄补贴能不能补发？ | 3→0 | qa-003/department_scope, reg-016/department_scope, reg-016/department_scope |
| s1-real-0004 | 驾照年审过期该如何处理？ | 3→1 | qa-004/department_scope, reg-007/department_scope |
| s1-real-0006 | 女性生产线操作员满50岁能不能办理退休？ | 3→1 | qa-006/department_scope, reg-004/department_scope |
| s1-real-0007 | 能否先休育儿假再休产假？ | 3→2 | reg-004/department_scope |
| s1-real-0008 | 农村自建房、宅基地的遗产继承问题 | 3→2 | qa-008/department_scope |
| s1-real-0011 | 单人低保申请条件和低保边缘家庭认定条件 | 3→2 | qa-011/department_scope |
| s1-real-0012 | 婚前购房，婚后办证算几套房？ | 3→1 | reg-005/department_scope, reg-005/department_scope |
| s1-real-0013 | 怎样办理出国护照？ | 3→1 | qa-013/department_scope, reg-005/department_scope |
| s1-real-0014 | 毕业后学校将个人档案转至当地人才中心托管，现需查询个 | 3→1 | qa-014/department_scope, qa-002/department_scope |
| s1-real-0015 | 职工医保需要交满多少年？ | 3→0 | qa-015/department_scope, reg-019/department_scope, reg-019/department_scope |
| s1-real-0016 | “居住权”如何设立？何时生效？ | 3→1 | qa-016/department_scope, qa-016/department_scope |
| s1-real-0017 | “居住权”可以转让、继承、出租吗？ | 3→2 | qa-016/department_scope |
| s1-real-0018 | 居住权首次登记的申请材料有哪些？ | 3→1 | qa-016/department_scope, qa-016/department_scope |
| s1-real-0019 | 居住权的注意事项有哪些？ | 3→1 | qa-016/department_scope, qa-016/department_scope |
| s1-real-0020 | 现在办理不动产登记业务一般需要多长时间？ | 3→2 | qa-017/department_scope |
| s1-real-0021 | 父亲90岁，因年迈行动不便，无法到登记窗口现场办理房 | 3→2 | qa-017/department_scope |
| s1-real-0023 | 在河源市区的房屋办理了银行抵押，在抵押情况下怎么办理 | 3→1 | qa-017/department_scope, qa-017/department_scope |
| s1-real-0025 | 残疾人“两项补贴”政策办理条件是什么？到哪里办理？ | 3→2 | qa-020/department_scope |
| s1-real-0026 | 城乡低保政策申请条件是什么？需要哪些材料？到哪里申请 | 3→2 | qa-021/department_scope |
| s1-real-0027 | 临时救助政策申请条件是什么？需要哪些材料？到哪里申请 | 3→2 | qa-022/department_scope |
| s1-real-0028 | 城乡特困人员政策申请条件是什么？需要哪些材料？到哪里 | 3→1 | qa-022/department_scope, qa-021/department_scope |
| s1-real-0029 | 职业培训补贴如何申领？ | 3→0 | qa-024/department_scope, reg-024/department_scope, reg-019/department_scope |
| s1-real-0030 | 个体经营或灵活就业人员就业登记的范围是什么？ | 3→1 | qa-025/department_scope, reg-019/department_scope |
| s1-real-0032 | 《兰陵县矿产资源总体规划（2021—2025年）》编 | 3→0 | qa-027/department_scope, reg-023/department_scope, reg-025/department_scope |
| s1-real-0034 | 《兰陵县县级教学成果奖励办法》中的评审标准有那些？ | 3→1 | reg-024/department_scope, reg-024/department_scope |
| s1-real-0035 | 《兰陵县残疾预防行动计划（2023—2025年）》的 | 3→0 | qa-030/department_scope, reg-024/department_scope, reg-024/department_scope |
| s1-real-0036 | 福彩圆梦·孤儿助学工程办理条件是什么？到哪里办理？ | 3→2 | reg-024/department_scope |
| s1-real-0037 | 什么是国有土地有偿使用制度？土地有偿使用方式有哪些？ | 3→0 | qa-032/department_scope, reg-002/department_scope, reg-010/department_scope |
| s1-real-0038 | 什么是国有土地使用权划拨？划拨土地范围有哪些？ | 3→1 | qa-033/department_scope, reg-010/department_scope |
| s1-real-0041 | 什么情形不能纳入低保范围？ | 3→2 | qa-036/department_scope |
| s1-real-0042 | 年老体弱是否就能办理低保？有多个子女、子女购买机动车 | 3→1 | qa-037/department_scope, qa-036/department_scope |
| s1-real-0043 | 为什么二轮土地延包后“增人不增地，减人不减地”？ | 3→2 | qa-038/department_scope |
| s1-real-0044 | 地震灾害如何分级？ | 3→0 | qa-039/department_scope, reg-009/department_scope, reg-009/department_scope |
| s1-real-0045 | 灾后住房倒塌或严重损坏，如何申请重建补助？ | 3→2 | reg-009/department_scope |
| s1-real-0046 | 灾害发生后，如何求救或报告灾情？ | 3→0 | qa-041/department_scope, reg-009/department_scope, reg-009/department_scope |
| s1-real-0047 | 新方案在提升政务服务效率方面提出了“1530”和“2 | 3→1 | reg-024/department_scope, qa-044/department_scope |
| s1-real-0048 | 中小企业融资难、融资贵问题备受关注，新方案有哪些超越 | 3→1 | reg-024/department_scope, reg-024/department_scope |
| s1-real-0049 | 《方案》在“优化人才和就业服务”方面有哪些创新举措？ | 3→0 | qa-044/department_scope, reg-024/department_scope, reg-024/department_scope |
| s1-real-0050 | 为保证当事人顺利办理婚姻登记，还有什么需要特别注意的 | 3→0 | reg-005/department_scope, reg-005/department_scope, reg-005/department_scope |
| s1-real-0051 | 若办理婚姻登记的一方是内地居民，另一方是外国人、港澳 | 3→0 | qa-045/department_scope, reg-005/department_scope, qa-045/department_scope |
| s1-real-0052 | “全国通办”以后，离婚申请和离婚登记可在不同的婚姻登 | 3→0 | qa-045/department_scope, qa-045/department_scope, reg-005/department_scope |
| s1-real-0053 | 双方当事人原来都是内地居民，在内地办理的结婚登记，现 | 3→0 | qa-045/department_scope, reg-005/department_scope, reg-005/department_scope |
| s1-real-0054 | 试用期、年休假期间能少发工资吗？ | 3→0 | reg-007/department_scope, reg-007/department_scope, reg-007/department_scope |
| s1-real-0056 | 生育保险可以报销哪些费用？具体怎么保障? | 3→1 | reg-019/department_scope, reg-019/department_scope |
| s1-real-0057 | 我把房子挂在网上做民宿，为什么每个月需要缴纳个人所得 | 3→1 | qa-016/department_scope, qa-002/department_scope |
| s1-real-0059 | 本次购房资助政策的适用范围和时间是什么？ | 3→2 | reg-010/department_scope |
| s1-real-0062 | 人才购房补贴申请要满足哪些条件？ | 3→2 | qa-044/department_scope |
| s1-real-0063 | 企业职工到底多少岁可以退休？ | 3→1 | qa-006/department_scope, reg-019/department_scope |
| s1-real-0064 | 特困人员救助供养国家层面的现行政策依据有哪些？ | 3→2 | reg-024/department_scope |
| s1-real-0065 | 请问如何在线预约婚姻登记? | 3→1 | reg-005/department_scope, reg-005/department_scope |
| s1-real-0066 | “福彩圆梦·孤儿助学工程”发放程序是怎样？ | 3→2 | reg-024/department_scope |
| s1-real-0067 | 职工医保个人账户可以给家人使用吗？ | 3→0 | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope |
| s1-real-0069 | 办理企业职工养老保险退休需要满足什么条件？ | 3→0 | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope |
| s1-real-0070 | 申办民办职业培训机构需要哪些条件？ | 3→2 | qa-024/department_scope |
| s1-real-0071 | 公民的民族成份如何确认登记? | 3→1 | reg-005/department_scope, reg-005/department_scope |
| s1-real-0072 | 请问教师资格证认定需要什么条件？流程是怎样的？需要提 | 3→1 | reg-002/department_scope, reg-005/department_scope |

**admin/-/secret**：影响 0 条（丢光 0 条），丢弃合计 0 条

## V2-全量+部门空

71 篇 public + 部门留空，另留 2 条纯合成越权样本（推荐）

**clerk/housing/internal**：影响 0 条（丢光 0 条），丢弃合计 0 条

**admin/-/secret**：影响 0 条（丢光 0 条），丢弃合计 0 条

## V3-只修夹具

夹具只留 2 条纯合成越权样本，不再覆盖真实 doc_id（最小改动）

**clerk/housing/internal**：影响 0 条（丢光 0 条），丢弃合计 0 条

**admin/-/secret**：影响 0 条（丢光 0 条），丢弃合计 0 条

