# WP7 / E198：S1 100 条候选清单（73 现有 + 27 新增，**未并入正式评测集**）

> 生成：2026-11-30 · 数据源 `_wp7_e198/s1-100-candidates.jsonl`（100 行）

## 结论

- 现有正式集 `s1-eval-set-v1.jsonl` = **73** 条（逐字复制进本清单，`role=existing`，未改任何原字段值）。
- 距 100 条缺口 = **27** 条，本清单补齐 **27** 条 （`role=proposed`、`origin=proposed`、`split=proposed`、`id=s1-prop-*`）。
- 27 条**全部现网重取核验**：HTTP 200 = 27/27，答案文本去空白后与页面**逐字一致** = 27/27。
- 这 27 条**只是候选**，是否并入正式集由 lead 决定；本文件不修改、不冒充任何现有评测集条目。

## 新增 27 条的来源分布

| 站点（官方） | 新增 | 累计（73+新增） |
|---|---:|---:|
| 兰陵县政府·政策问答平台 | +7 | 19 |
| 荆州市政府·E线问答 | +5 | 20 |
| 蒙阴县政府·政策问答库 | +4 | 12 |
| 鹤峰县政府·政策问答库 | +3 | 10 |
| 开鲁县政府·政策问答库 | +3 | 8 |
| 河源市自然资源局·一问一答 | +3 | 12 |
| 商河县政府·政策问答 | +2 | 7 |
| **合计** | **+27** | **100** |

## 子场景分布（100 条）

| 子场景 | 条数 |
|---|---:|
| 政策条款查询 | 38 |
| 办事条件 | 22 |
| 材料清单 | 21 |
| 标准与时限 | 16 |
| 不可回答 | 3 |

## 逐条清单（新增 27 条）

| # | id | query | 官方页 URL | 发布 | 子场景 | 核验 |
|---:|---|---|---|---|---|---|
| 1 | `s1-prop-0001` | 购买时怎么查看电动自行车是否“合标”？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202304/t20230412_826538.shtml | 2023-03-16 | 标准与时限 | 200/逐字一致 |
| 2 | `s1-prop-0002` | 无房证明在哪里开？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202306/t20230602_838364.shtml | 2023-06-02 | 材料清单 | 200/逐字一致 |
| 3 | `s1-prop-0003` | 电动自行车新规施行后，什么情况下可以上路行驶？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202304/t20230412_826544.shtml | 2023-03-10 | 材料清单 | 200/逐字一致 |
| 4 | `s1-prop-0004` | 【E线问答】新建商品房办证需准备哪些资料？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202101/t20210121_563322.shtml | 2021-01-21 | 材料清单 | 200/逐字一致 |
| 5 | `s1-prop-0005` | 外省户籍子女如何参加荆州高考？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202305/t20230529_837185.shtml | 2023-05-29 | 材料清单 | 200/逐字一致 |
| 6 | `s1-prop-0006` | 新的城乡居民医保政策调整后主要有哪些变化？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxylbzj/202312/t20231218_1529962.shtml | 2023-12-18 | 政策条款查询 | 200/逐字一致 |
| 7 | `s1-prop-0007` | 对于推动《全国固定资产投资项目代码编码规范》国家标准实施，下一步有何考虑？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxzfhcxjsj/202305/t20230526_1445423.shtml | 2023-04-26 | 标准与时限 | 200/逐字一致 |
| 8 | `s1-prop-0008` | 对城市范围内违规噪声污染的处罚？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxzfhcxjsj/202112/t20211227_1226136.shtml | 2021-12-27 | 办事条件 | 200/逐字一致 |
| 9 | `s1-prop-0009` | 公积金办理住房贷款借款人需要什么材料？ | http://www.kailu.gov.cn/jlhd/zcwdk/ggsy/202405/t20240522_801248.html | 2024-10-23 | 材料清单 | 200/逐字一致 |
| 10 | `s1-prop-0010` | 2024年医保缴费方式是什么？ | http://www.kailu.gov.cn/jlhd/zcwdk/ysws/202410/t20241030_897857.html | 2024-06-13 | 办事条件 | 200/逐字一致 |
| 11 | `s1-prop-0011` | 参加居民医保后有什么待遇？ | http://www.kailu.gov.cn/jlhd/zcwdk/ysws/202405/t20240521_800825.html | 2024-05-14 | 标准与时限 | 200/逐字一致 |
| 12 | `s1-prop-0012` | 【文字】2022年冬季普通高中学业水平合格考试有什么注意事项吗？ | http://www.mengyin.gov.cn/info/9803/154701.htm | 2022-12-05 | 材料清单 | 200/逐字一致 |
| 13 | `s1-prop-0013` | 蒙阴县粮食应急响应措施有哪些？ | http://www.mengyin.gov.cn/info/9802/155092.htm | 2022-12-06 | 政策条款查询 | 200/逐字一致 |
| 14 | `s1-prop-0014` | 什么是洪水防御Ⅳ级、Ⅲ级、Ⅱ级、Ⅰ级应急响应？ | http://www.mengyin.gov.cn/info/9814/154579.htm | 2022-11-17 | 办事条件 | 200/逐字一致 |
| 15 | `s1-prop-0015` | 《兰陵县全国基层中医药工作示范县创建工作实施方案》主要任务是什么？ | http://lanling.gov.cn/info/11530/73466.htm | 2023-04-20 | 政策条款查询 | 200/逐字一致 |
| 16 | `s1-prop-0016` | 《兰陵县人民政府重大行政决策程序规定》中决策执行、监督和法律责任如何？ | http://lanling.gov.cn/info/11460/67476.htm | 2023-07-05 | 政策条款查询 | 200/逐字一致 |
| 17 | `s1-prop-0017` | 《兰陵县县属国有独资公司监事会管理暂行办法》中监事会的职责是什么？ | http://lanling.gov.cn/info/11461/67493.htm | 2022-12-18 | 政策条款查询 | 200/逐字一致 |
| 18 | `s1-prop-0018` | 通过什么模式实现“跨域通办”？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_695994.html | 2026-03-23 | 政策条款查询 | 200/逐字一致 |
| 19 | `s1-prop-0019` | 谁可以查询不动产登记资料？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_651116.html | 2025-04-03 | 材料清单 | 200/逐字一致 |
| 20 | `s1-prop-0020` | 不动产在市区范围，我已经结清了银行贷款，还要去市不动产登记中心办理解押手续吗？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_646700.html | 2025-03-05 | 办事条件 | 200/逐字一致 |
| 21 | `s1-prop-0021` | 《2022年食品安全监管工作实施计划》中的食品生产企业整治有什么目标任务？ | http://lanling.gov.cn/info/11474/67432.htm | 2023-07-05 | 材料清单 | 200/逐字一致 |
| 22 | `s1-prop-0022` | 为深化集成创新，推进政务服务便捷高效的举措有哪些？ | http://www.shanghe.gov.cn/gongkai/channel_63d9da4610777afa7553e1e6/?docid=692d0f1a2721202154bad52f | 2024-08-31 | 政策条款查询 | 200/逐字一致 |
| 23 | `s1-prop-0023` | 为完善服务方式，推进政务服务公平普惠的举措有哪些？ | http://www.shanghe.gov.cn/gongkai/channel_63d9da4610777afa7553e1e6/?docid=692d106cd5cb009bb3bad526 | 2024-08-31 | 政策条款查询 | 200/逐字一致 |
| 24 | `s1-prop-0024` | 文化产业赋能乡村振兴新路径主要包括哪几个方面？ | http://lanling.gov.cn/info/11469/73457.htm | 2023-04-20 | 标准与时限 | 200/逐字一致 |
| 25 | `s1-prop-0025` | 《兰陵县县属国有企业重大事项管理办法》的重大事项内容是什么？ | http://lanling.gov.cn/info/11461/67484.htm | 2022-12-18 | 政策条款查询 | 200/逐字一致 |
| 26 | `s1-prop-0026` | 《兰陵县人民政府重大行政决策程序规定》中公众如何参与？ | http://lanling.gov.cn/info/11460/67471.htm | 2023-07-05 | 政策条款查询 | 200/逐字一致 |
| 27 | `s1-prop-0027` | 【文字】如何做好2022年下半年高等教育自学考试毕业申报？ | http://www.mengyin.gov.cn/info/9803/154718.htm | 2022-11-23 | 材料清单 | 200/逐字一致 |

## 附录：全 100 条一览（query / URL / 来源 / 状态）

| # | id | role | query | URL | 来源 | 子场景 | 状态 |
|---:|---|---|---|---|---|---|---|
| 1 | `s1-real-0001` | existing | 老小区更换电梯能用维修基金吗？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202610/t20261019_1141030.shtml | 荆州市政府·E线问答 | 政策条款查询 | WP3 已定位官方材料 |
| 2 | `s1-real-0002` | existing | 居住证如何办理？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086917.shtml | 荆州市政府·E线问答 | 材料清单 | WP3 已定位官方材料 |
| 3 | `s1-real-0003` | existing | 没有领取的高龄补贴能不能补发？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086920.shtml | 荆州市政府·E线问答 | 标准与时限 | WP3 已定位官方材料 |
| 4 | `s1-real-0004` | existing | 驾照年审过期该如何处理？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086924.shtml | 荆州市政府·E线问答 | 办事条件 | WP3 已定位官方材料 |
| 5 | `s1-real-0005` | existing | 公积金能不能提取交物业费？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086930.shtml | 荆州市政府·E线问答 | 办事条件 | WP3 已定位官方材料 |
| 6 | `s1-real-0006` | existing | 女性生产线操作员满50岁能不能办理退休？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086931.shtml | 荆州市政府·E线问答 | 不可回答 | WP3 已定位官方材料 |
| 7 | `s1-real-0007` | existing | 能否先休育儿假再休产假？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086937.shtml | 荆州市政府·E线问答 | 政策条款查询 | WP3 已定位官方材料 |
| 8 | `s1-real-0008` | existing | 农村自建房、宅基地的遗产继承问题 | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086926.shtml | 荆州市政府·E线问答 | 政策条款查询 | WP3 已定位官方材料 |
| 9 | `s1-real-0009` | existing | 购房商转公贷款需要准备什么材料？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086947.shtml | 荆州市政府·E线问答 | 材料清单 | WP3 已定位官方材料 |
| 10 | `s1-real-0010` | existing | 开放式厨房能开通天然气吗？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086953.shtml | 荆州市政府·E线问答 | 政策条款查询 | WP3 已定位官方材料 |
| 11 | `s1-real-0011` | existing | 单人低保申请条件和低保边缘家庭认定条件 | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202605/t20260507_1086914.shtml | 荆州市政府·E线问答 | 办事条件 | WP3 已定位官方材料 |
| 12 | `s1-real-0012` | existing | 婚前购房，婚后办证算几套房？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202101/t20210129_565966.shtml | 荆州市政府·E线问答 | 政策条款查询 | WP3 已定位官方材料 |
| 13 | `s1-real-0013` | existing | 怎样办理出国护照？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202305/t20230529_837184.shtml | 荆州市政府·E线问答 | 不可回答 | WP3 已定位官方材料 |
| 14 | `s1-real-0014` | existing | 毕业后学校将个人档案转至当地人才中心托管，现需查询个人档案具体在何处 | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202305/t20230525_836701.shtml | 荆州市政府·E线问答 | 不可回答 | WP3 已定位官方材料 |
| 15 | `s1-real-0015` | existing | 职工医保需要交满多少年？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202101/t20210121_563316.shtml | 荆州市政府·E线问答 | 政策条款查询 | WP3 已定位官方材料 |
| 16 | `s1-real-0016` | existing | “居住权”如何设立？何时生效？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_715680.html | 河源市自然资源局·一问一答 | 政策条款查询 | WP3 已定位官方材料 |
| 17 | `s1-real-0017` | existing | “居住权”可以转让、继承、出租吗？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_715680.html | 河源市自然资源局·一问一答 | 政策条款查询 | WP3 已定位官方材料 |
| 18 | `s1-real-0018` | existing | 居住权首次登记的申请材料有哪些？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_715680.html | 河源市自然资源局·一问一答 | 材料清单 | WP3 已定位官方材料 |
| 19 | `s1-real-0019` | existing | 居住权的注意事项有哪些？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_715680.html | 河源市自然资源局·一问一答 | 政策条款查询 | WP3 已定位官方材料 |
| 20 | `s1-real-0020` | existing | 现在办理不动产登记业务一般需要多长时间？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_679527.html | 河源市自然资源局·一问一答 | 标准与时限 | WP3 已定位官方材料 |
| 21 | `s1-real-0021` | existing | 父亲90岁，因年迈行动不便，无法到登记窗口现场办理房产继承，该如何申 | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_679527.html | 河源市自然资源局·一问一答 | 办事条件 | WP3 已定位官方材料 |
| 22 | `s1-real-0022` | existing | 国家机关如何查询不动产信息? | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_660359.html | 河源市自然资源局·一问一答 | 材料清单 | WP3 已定位官方材料 |
| 23 | `s1-real-0023` | existing | 在河源市区的房屋办理了银行抵押，在抵押情况下怎么办理过户呢？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_679527.html | 河源市自然资源局·一问一答 | 办事条件 | WP3 已定位官方材料 |
| 24 | `s1-real-0024` | existing | 办理非公证继承登记业务需要提供什么材料？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_646698.html | 河源市自然资源局·一问一答 | 材料清单 | WP3 已定位官方材料 |
| 25 | `s1-real-0025` | existing | 残疾人“两项补贴”政策办理条件是什么？到哪里办理？ | http://lanling.gov.cn/info/11459/67848.htm | 兰陵县政府·政策问答平台 | 办事条件 | WP3 已定位官方材料 |
| 26 | `s1-real-0026` | existing | 城乡低保政策申请条件是什么？需要哪些材料？到哪里申请？怎样申请？ | http://lanling.gov.cn/info/11459/67966.htm | 兰陵县政府·政策问答平台 | 材料清单 | WP3 已定位官方材料 |
| 27 | `s1-real-0027` | existing | 临时救助政策申请条件是什么？需要哪些材料？到哪里申请？怎样申请？ | http://lanling.gov.cn/info/11459/73863.htm | 兰陵县政府·政策问答平台 | 材料清单 | WP3 已定位官方材料 |
| 28 | `s1-real-0028` | existing | 城乡特困人员政策申请条件是什么？需要哪些材料？到哪里申请？怎样申请？ | http://lanling.gov.cn/info/11459/73862.htm | 兰陵县政府·政策问答平台 | 办事条件 | WP3 已定位官方材料 |
| 29 | `s1-real-0029` | existing | 职业培训补贴如何申领？ | http://lanling.gov.cn/info/11462/67960.htm | 兰陵县政府·政策问答平台 | 办事条件 | WP3 已定位官方材料 |
| 30 | `s1-real-0030` | existing | 个体经营或灵活就业人员就业登记的范围是什么？ | http://lanling.gov.cn/info/11462/67956.htm | 兰陵县政府·政策问答平台 | 办事条件 | WP3 已定位官方材料 |
| 31 | `s1-real-0031` | existing | 《兰陵县婴幼儿照护服务示范县创建活动工作方案》在何背景下制定？ | http://lanling.gov.cn/info/11530/83517.htm | 兰陵县政府·政策问答平台 | 政策条款查询 | WP3 已定位官方材料 |
| 32 | `s1-real-0032` | existing | 《兰陵县矿产资源总体规划（2021—2025年）》编制依据是？ | http://lanling.gov.cn/info/11463/83512.htm | 兰陵县政府·政策问答平台 | 政策条款查询 | WP3 已定位官方材料 |
| 33 | `s1-real-0033` | existing | 《兰陵县人民政府重大行政决策程序规定》中风险评估怎么开展？ | http://lanling.gov.cn/info/11460/67473.htm | 兰陵县政府·政策问答平台 | 政策条款查询 | WP3 已定位官方材料 |
| 34 | `s1-real-0034` | existing | 《兰陵县县级教学成果奖励办法》中的评审标准有那些？ | http://lanling.gov.cn/info/11456/67337.htm | 兰陵县政府·政策问答平台 | 标准与时限 | WP3 已定位官方材料 |
| 35 | `s1-real-0035` | existing | 《兰陵县残疾预防行动计划（2023—2025年）》的“主要指标”是什 | http://lanling.gov.cn/info/11531/77178.htm | 兰陵县政府·政策问答平台 | 标准与时限 | WP3 已定位官方材料 |
| 36 | `s1-real-0036` | existing | 福彩圆梦·孤儿助学工程办理条件是什么？到哪里办理？ | http://lanling.gov.cn/info/11459/73861.htm | 兰陵县政府·政策问答平台 | 标准与时限 | WP3 已定位官方材料 |
| 37 | `s1-real-0037` | existing | 什么是国有土地有偿使用制度？土地有偿使用方式有哪些？ | http://www.mengyin.gov.cn/info/9811/254452.htm | 蒙阴县政府·政策问答库 | 政策条款查询 | WP3 已定位官方材料 |
| 38 | `s1-real-0038` | existing | 什么是国有土地使用权划拨？划拨土地范围有哪些？ | http://www.mengyin.gov.cn/info/9811/254462.htm | 蒙阴县政府·政策问答库 | 政策条款查询 | WP3 已定位官方材料 |
| 39 | `s1-real-0039` | existing | 没有入住是否可以不交物业服务费? | http://www.mengyin.gov.cn/info/9812/154477.htm | 蒙阴县政府·政策问答库 | 政策条款查询 | WP3 已定位官方材料 |
| 40 | `s1-real-0040` | existing | 什么是处方药和非处方药？ | http://www.mengyin.gov.cn/info/9822/154559.htm | 蒙阴县政府·政策问答库 | 政策条款查询 | WP3 已定位官方材料 |
| 41 | `s1-real-0041` | existing | 什么情形不能纳入低保范围？ | http://www.mengyin.gov.cn/info/9807/154553.htm | 蒙阴县政府·政策问答库 | 办事条件 | WP3 已定位官方材料 |
| 42 | `s1-real-0042` | existing | 年老体弱是否就能办理低保？有多个子女、子女购买机动车、商品房的是否不 | http://www.mengyin.gov.cn/info/9807/154552.htm | 蒙阴县政府·政策问答库 | 办事条件 | WP3 已定位官方材料 |
| 43 | `s1-real-0043` | existing | 为什么二轮土地延包后“增人不增地，减人不减地”？ | http://www.mengyin.gov.cn/info/9815/155309.htm | 蒙阴县政府·政策问答库 | 政策条款查询 | WP3 已定位官方材料 |
| 44 | `s1-real-0044` | existing | 地震灾害如何分级？ | http://www.mengyin.gov.cn/info/9819/154942.htm | 蒙阴县政府·政策问答库 | 标准与时限 | WP3 已定位官方材料 |
| 45 | `s1-real-0045` | existing | 灾后住房倒塌或严重损坏，如何申请重建补助？ | http://www.shanghe.gov.cn/gongkai/channel_63d9da4610777afa7553e1e6/?docid=688b17dc14037f8e66d76f48 | 商河县政府·政策问答 | 材料清单 | input.documents 非空 |
| 46 | `s1-real-0046` | existing | 灾害发生后，如何求救或报告灾情？ | http://www.shanghe.gov.cn/gongkai/channel_63d9da4610777afa7553e1e6/?docid=688b16606a554bd1f94556de | 商河县政府·政策问答 | 标准与时限 | input.documents 非空 |
| 47 | `s1-real-0047` | existing | 新方案在提升政务服务效率方面提出了“1530”和“2110”等新概念 | http://www.shanghe.gov.cn/gongkai/channel_63d9da4610777afa7553e1e6/?docid=691c19ae9837b20f0a448fa7 | 商河县政府·政策问答 | 政策条款查询 | input.documents 非空 |
| 48 | `s1-real-0048` | existing | 中小企业融资难、融资贵问题备受关注，新方案有哪些超越传统信贷支持的创 | http://www.shanghe.gov.cn/gongkai/channel_63d9da4610777afa7553e1e6/?docid=691c19a45e90cc8893e1ffcb | 商河县政府·政策问答 | 政策条款查询 | input.documents 非空 |
| 49 | `s1-real-0049` | existing | 《方案》在“优化人才和就业服务”方面有哪些创新举措？ | http://www.shanghe.gov.cn/gongkai/channel_63d9da4610777afa7553e1e6/?docid=691c1a0d04bd69f825e20079 | 商河县政府·政策问答 | 政策条款查询 | input.documents 非空 |
| 50 | `s1-real-0050` | existing | 为保证当事人顺利办理婚姻登记，还有什么需要特别注意的吗？ | https://www.ahhs.gov.cn/xxgk/openness/detail/content/6825b33588668886038b456c.html | 含山县民政局·回应关切 | 材料清单 | WP3 已定位官方材料 |
| 51 | `s1-real-0051` | existing | 若办理婚姻登记的一方是内地居民，另一方是外国人、港澳台居民或者华侨， | https://www.ahhs.gov.cn/xxgk/openness/detail/content/6825b33588668886038b456c.html | 含山县民政局·回应关切 | 办事条件 | WP3 已定位官方材料 |
| 52 | `s1-real-0052` | existing | “全国通办”以后，离婚申请和离婚登记可在不同的婚姻登记机关办理吗？ | https://www.ahhs.gov.cn/xxgk/openness/detail/content/6825b33588668886038b456c.html | 含山县民政局·回应关切 | 政策条款查询 | WP3 已定位官方材料 |
| 53 | `s1-real-0053` | existing | 双方当事人原来都是内地居民，在内地办理的结婚登记，现在居住在香港，身 | https://www.ahhs.gov.cn/xxgk/openness/detail/content/6825b33588668886038b456c.html | 含山县民政局·回应关切 | 办事条件 | WP3 已定位官方材料 |
| 54 | `s1-real-0054` | existing | 试用期、年休假期间能少发工资吗？ | http://www.kailu.gov.cn/jlhd/zcwdk/shbx/202602/t20260205_1032675.html | 开鲁县政府·政策问答库 | 政策条款查询 | 无材料 |
| 55 | `s1-real-0055` | existing | 铁路对未满14周岁的儿童，购票乘车是如何规定的？ | http://www.kailu.gov.cn/jlhd/zcwdk/cl/202608/t20260825_1067889.html | 开鲁县政府·政策问答库 | 标准与时限 | 无材料 |
| 56 | `s1-real-0056` | existing | 生育保险可以报销哪些费用？具体怎么保障? | http://www.kailu.gov.cn/jlhd/zcwdk/sysy/202605/t20260507_1046458.html | 开鲁县政府·政策问答库 | 政策条款查询 | 无材料 |
| 57 | `s1-real-0057` | existing | 我把房子挂在网上做民宿，为什么每个月需要缴纳个人所得税？这税是怎么算 | http://www.kailu.gov.cn/jlhd/zcwdk/nashui/202611/t20261126_1084447.html | 开鲁县政府·政策问答库 | 政策条款查询 | 无材料 |
| 58 | `s1-real-0058` | existing | 个人首次购买住房，面积为120平米以上，契税税率是多少？ | http://www.kailu.gov.cn/jlhd/zcwdk/nashui/202406/t20240613_842988.html | 开鲁县政府·政策问答库 | 标准与时限 | 无材料 |
| 59 | `s1-real-0059` | existing | 本次购房资助政策的适用范围和时间是什么？ | http://www.wuxi.gov.cn/doc/2026/04/13/4758958.shtml | 无锡市政府·一问一答 | 标准与时限 | 无材料 |
| 60 | `s1-real-0060` | existing | 申请购房资助的家庭要满足哪些条件？ | http://www.wuxi.gov.cn/doc/2026/04/13/4758958.shtml | 无锡市政府·一问一答 | 办事条件 | 无材料 |
| 61 | `s1-real-0061` | existing | 什么是“购房资助资格凭证”？有效期多久？ | http://www.wuxi.gov.cn/doc/2026/04/13/4758958.shtml | 无锡市政府·一问一答 | 标准与时限 | 无材料 |
| 62 | `s1-real-0062` | existing | 人才购房补贴申请要满足哪些条件？ | http://www.wuxi.gov.cn/doc/2026/04/13/4758956.shtml | 无锡市政府·一问一答 | 办事条件 | 无材料 |
| 63 | `s1-real-0063` | existing | 企业职工到底多少岁可以退休？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxrlzyhshbzj/202301/t20230129_1399529.shtml | 鹤峰县政府·政策问答库 | 标准与时限 | 无材料 |
| 64 | `s1-real-0064` | existing | 特困人员救助供养国家层面的现行政策依据有哪些？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxmzj/202611/t20261109_1850108.shtml | 鹤峰县政府·政策问答库 | 政策条款查询 | 无材料 |
| 65 | `s1-real-0065` | existing | 请问如何在线预约婚姻登记? | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxmzj/202611/t20261109_1850099.shtml | 鹤峰县政府·政策问答库 | 材料清单 | 无材料 |
| 66 | `s1-real-0066` | existing | “福彩圆梦·孤儿助学工程”发放程序是怎样？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxmzj/202611/t20261109_1850083.shtml | 鹤峰县政府·政策问答库 | 办事条件 | 无材料 |
| 67 | `s1-real-0067` | existing | 职工医保个人账户可以给家人使用吗？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxylbzj/202301/t20230130_1400124.shtml | 鹤峰县政府·政策问答库 | 政策条款查询 | 无材料 |
| 68 | `s1-real-0068` | existing | 我的孩子因身体原因需要延缓入学或者休学，请问我要准备哪些材料？有什么 | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxjyj/202302/t20230203_1402618.shtml | 鹤峰县政府·政策问答库 | 材料清单 | 无材料 |
| 69 | `s1-real-0069` | existing | 办理企业职工养老保险退休需要满足什么条件？ | http://www.xianfeng.gov.cn/xxgk/gkml/qtzdgknr/zcwd/xrsj/202408/t20240805_1603138.shtml | 咸丰县政府·政策问答库 | 办事条件 | 无材料 |
| 70 | `s1-real-0070` | existing | 申办民办职业培训机构需要哪些条件？ | http://www.xianfeng.gov.cn/xxgk/gkml/qtzdgknr/zcwd/xrsj/202201/t20220108_1513261.shtml | 咸丰县政府·政策问答库 | 办事条件 | 无材料 |
| 71 | `s1-real-0071` | existing | 公民的民族成份如何确认登记? | http://www.xianfeng.gov.cn/xxgk/gkml/qtzdgknr/zcwd/xmzj/202405/t20240514_1577472.shtml | 咸丰县政府·政策问答库 | 政策条款查询 | 无材料 |
| 72 | `s1-real-0072` | existing | 请问教师资格证认定需要什么条件？流程是怎样的？需要提交哪些资料？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxjyj/202302/t20230203_1402611.shtml | 鹤峰县政府·政策问答库 | 材料清单 | 无材料 |
| 73 | `s1-real-0073` | existing | 投资未满25%的国有建设用地使用权或分期开发项目，能办理抵押登记融资 | http://zrzygh.qingdao.gov.cn/rdzt_41/ywzt_41/hqjycs/zcfgyjd/bdcgl/zcwj/ywyd/202606/t20260602_10623908.shtml | 青岛市自然资源和规划局·一问一答 | 政策条款查询 | 无材料 |
| 74 | `s1-prop-0001` | proposed | 购买时怎么查看电动自行车是否“合标”？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202304/t20230412_826538.shtml | proposed | 标准与时限 | 候选·现网200+逐字核验 |
| 75 | `s1-prop-0002` | proposed | 无房证明在哪里开？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202306/t20230602_838364.shtml | proposed | 材料清单 | 候选·现网200+逐字核验 |
| 76 | `s1-prop-0003` | proposed | 电动自行车新规施行后，什么情况下可以上路行驶？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202304/t20230412_826544.shtml | proposed | 材料清单 | 候选·现网200+逐字核验 |
| 77 | `s1-prop-0004` | proposed | 【E线问答】新建商品房办证需准备哪些资料？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202101/t20210121_563322.shtml | proposed | 材料清单 | 候选·现网200+逐字核验 |
| 78 | `s1-prop-0005` | proposed | 外省户籍子女如何参加荆州高考？ | https://www.jingzhou.gov.cn/zfwhd/zskwd/hdzsk/exwd/202305/t20230529_837185.shtml | proposed | 材料清单 | 候选·现网200+逐字核验 |
| 79 | `s1-prop-0006` | proposed | 新的城乡居民医保政策调整后主要有哪些变化？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxylbzj/202312/t20231218_1529962.shtml | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 80 | `s1-prop-0007` | proposed | 对于推动《全国固定资产投资项目代码编码规范》国家标准实施，下一步有何 | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxzfhcxjsj/202305/t20230526_1445423.shtml | proposed | 标准与时限 | 候选·现网200+逐字核验 |
| 81 | `s1-prop-0008` | proposed | 对城市范围内违规噪声污染的处罚？ | http://www.hefeng.gov.cn/zcwd/zcwdk/hfxzfhcxjsj/202112/t20211227_1226136.shtml | proposed | 办事条件 | 候选·现网200+逐字核验 |
| 82 | `s1-prop-0009` | proposed | 公积金办理住房贷款借款人需要什么材料？ | http://www.kailu.gov.cn/jlhd/zcwdk/ggsy/202405/t20240522_801248.html | proposed | 材料清单 | 候选·现网200+逐字核验 |
| 83 | `s1-prop-0010` | proposed | 2024年医保缴费方式是什么？ | http://www.kailu.gov.cn/jlhd/zcwdk/ysws/202410/t20241030_897857.html | proposed | 办事条件 | 候选·现网200+逐字核验 |
| 84 | `s1-prop-0011` | proposed | 参加居民医保后有什么待遇？ | http://www.kailu.gov.cn/jlhd/zcwdk/ysws/202405/t20240521_800825.html | proposed | 标准与时限 | 候选·现网200+逐字核验 |
| 85 | `s1-prop-0012` | proposed | 【文字】2022年冬季普通高中学业水平合格考试有什么注意事项吗？ | http://www.mengyin.gov.cn/info/9803/154701.htm | proposed | 材料清单 | 候选·现网200+逐字核验 |
| 86 | `s1-prop-0013` | proposed | 蒙阴县粮食应急响应措施有哪些？ | http://www.mengyin.gov.cn/info/9802/155092.htm | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 87 | `s1-prop-0014` | proposed | 什么是洪水防御Ⅳ级、Ⅲ级、Ⅱ级、Ⅰ级应急响应？ | http://www.mengyin.gov.cn/info/9814/154579.htm | proposed | 办事条件 | 候选·现网200+逐字核验 |
| 88 | `s1-prop-0015` | proposed | 《兰陵县全国基层中医药工作示范县创建工作实施方案》主要任务是什么？ | http://lanling.gov.cn/info/11530/73466.htm | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 89 | `s1-prop-0016` | proposed | 《兰陵县人民政府重大行政决策程序规定》中决策执行、监督和法律责任如何 | http://lanling.gov.cn/info/11460/67476.htm | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 90 | `s1-prop-0017` | proposed | 《兰陵县县属国有独资公司监事会管理暂行办法》中监事会的职责是什么？ | http://lanling.gov.cn/info/11461/67493.htm | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 91 | `s1-prop-0018` | proposed | 通过什么模式实现“跨域通办”？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_695994.html | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 92 | `s1-prop-0019` | proposed | 谁可以查询不动产登记资料？ | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_651116.html | proposed | 材料清单 | 候选·现网200+逐字核验 |
| 93 | `s1-prop-0020` | proposed | 不动产在市区范围，我已经结清了银行贷款，还要去市不动产登记中心办理解 | http://www.heyuan.gov.cn/bmjy/hyszrzyj/yhyshj/content/post_646700.html | proposed | 办事条件 | 候选·现网200+逐字核验 |
| 94 | `s1-prop-0021` | proposed | 《2022年食品安全监管工作实施计划》中的食品生产企业整治有什么目标 | http://lanling.gov.cn/info/11474/67432.htm | proposed | 材料清单 | 候选·现网200+逐字核验 |
| 95 | `s1-prop-0022` | proposed | 为深化集成创新，推进政务服务便捷高效的举措有哪些？ | http://www.shanghe.gov.cn/gongkai/channel_63d9da4610777afa7553e1e6/?docid=692d0f1a2721202154bad52f | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 96 | `s1-prop-0023` | proposed | 为完善服务方式，推进政务服务公平普惠的举措有哪些？ | http://www.shanghe.gov.cn/gongkai/channel_63d9da4610777afa7553e1e6/?docid=692d106cd5cb009bb3bad526 | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 97 | `s1-prop-0024` | proposed | 文化产业赋能乡村振兴新路径主要包括哪几个方面？ | http://lanling.gov.cn/info/11469/73457.htm | proposed | 标准与时限 | 候选·现网200+逐字核验 |
| 98 | `s1-prop-0025` | proposed | 《兰陵县县属国有企业重大事项管理办法》的重大事项内容是什么？ | http://lanling.gov.cn/info/11461/67484.htm | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 99 | `s1-prop-0026` | proposed | 《兰陵县人民政府重大行政决策程序规定》中公众如何参与？ | http://lanling.gov.cn/info/11460/67471.htm | proposed | 政策条款查询 | 候选·现网200+逐字核验 |
| 100 | `s1-prop-0027` | proposed | 【文字】如何做好2022年下半年高等教育自学考试毕业申报？ | http://www.mengyin.gov.cn/info/9803/154718.htm | proposed | 材料清单 | 候选·现网200+逐字核验 |

## 现有 73 条（按站点；query 与 URL 见正式集与 `_wp7_e198/material_map.md`）

| 站点 | 条数 | 自带 `input.documents` | WP3 已定位材料 | 无材料 |
|---|---:|---:|---:|---:|
| 荆州市政府·E线问答 | 15 | 0 | 15 | 0 |
| 兰陵县政府·政策问答平台 | 12 | 0 | 12 | 0 |
| 河源市自然资源局·一问一答 | 9 | 0 | 9 | 0 |
| 蒙阴县政府·政策问答库 | 8 | 0 | 8 | 0 |
| 鹤峰县政府·政策问答库 | 7 | 0 | 0 | 7 |
| 商河县政府·政策问答 | 5 | 5 | 0 | 0 |
| 开鲁县政府·政策问答库 | 5 | 0 | 0 | 5 |
| 含山县民政局·回应关切 | 4 | 0 | 4 | 0 |
| 无锡市政府·一问一答 | 4 | 0 | 0 | 4 |
| 咸丰县政府·政策问答库 | 3 | 0 | 0 | 3 |
| 青岛市自然资源和规划局·一问一答 | 1 | 0 | 0 | 1 |

## 抓不到 / 剔除的候选（如实登记）

| 站点 | 候选 | 原因 |
|---|---|---|
| 咸丰县政府·政策问答库 | 2 条（`t20260707_1817726`、`t20251112_1752914`） | **现网重取连续 3 次 TCP 超时（WinError 10060）**。历史采集池里有这两条（当时可达并已落盘），但本轮无法现网复核 → 按「未核实不入候选」剔除，改用兰陵/蒙阴替补 |
| 无锡市政府·一问一答 | 0 条可用 | 池内 2 条新页均 <120 字或与现有 4 条问句重复度 ≥0.55 |
| 青岛市自然资源和规划局 | 0 条 | 该栏目只 1 条且已被现有集使用 |
| 含山县民政局·回应关切 | 0 条 | 单页多问答，4 组已全部被现有集使用 |

## 去重与质量口径

- 与现有 73 条 query 的 3-gram Jaccard 重复度 **< 0.55**（站内互相比 **< 0.5**）才入候选；实测入选 27 条与现有集的最大重复度见 `selected_pool.json` 的 `dup` 字段。
- 答案长度 ≥ 120 字；问句以 `？` 结尾且 6–45 字；页面标题为问答体。
- 站点一律为政府/部门官网公开政策问答栏目。**12345 类来源本轮未取到**，实测：`https://www.gov.cn/zhengce/zcwd/` 与 `/zcwdk/` 均 404（无该问答栏目）；`https://www.gov.cn/hudong/` 是互动门户、无静态问答列表；`https://12345.beijing.gov.cn/` 在本机 DNS 解析失败（getaddrinfo 11001）。故 27 条全部来自已有 11 个政府问答栏目 —— 属来源覆盖的已知缺口，见 WP7-REPORT 未完成项。

## 复核命令

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\s3-eval
python -c "import json;rows=[json.loads(l) for l in open('_wp7_e198/s1-100-candidates.jsonl',encoding='utf-8')];print(len(rows), len([r for r in rows if r['role']=='proposed']))"
python _wp7_e198\harvest_candidates.py   # 重跑缺口采集 + 现网逐字核验
python _wp7_e198\dedupe_topup.py         # 去重补足到 27
python _wp7_e198\build_candidates.py     # 生成 100 行 + 口径核账
```
