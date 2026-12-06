# ACL 打标报告（候选，未激活）

- 生成：2026-11-30 23:07:37+0800｜脚本：`_wp11_acl_label/label_acl.py`
- 语料：`_cache/s1kb/corpus.jsonl`（**只读**，71 篇：qa_page 45 / regulation 26）
- 候选：`_wp11_acl_label/candidate_acl.jsonl`（73 行 = 真实 71 篇 + 合成越权样本 2 条）

> **状态：候选，未激活。** 本目录不改任何既有 ACL、不改语料、不改 `_wp10_acl/`；`run_s1_rag_eval.py` 的默认值仍是 `synthetic_acl.jsonl`，要试跑得显式 `--acl-file _wp11_acl_label/candidate_acl.jsonl`。

## 一、结论（三个数字）

1. **71/71 篇真实语料全部判 `public`、部门留空**（覆盖率 100%，旧夹具只有 3/71 = 4%）；
2. 非 public 的只有 **2 条合成越权样本**（secret/audit、sensitive/housing），它们的密级是夹具刻意设定，**不是对真实文档的打标**；
3. 与评测基线 `eval_acl.jsonl` **逐字节一致**（sha256 `58ce6c29d46bee0b`），离线检索核对：默认主体下 **0 丢弃**、73 条逐条决策与基线一致。

## 二、判据 → 实现映射

| 编号 | 判据（Spec） | 本目录怎么实现 | 本语料命中 |
|---|---|---|---|
| L1 | 站点白名单 → public | `acl_rules.site_allowed()`：host 命中 `.gov.cn` 后缀（另附 22 个观察域名清单核对） | 71/71 |
| L2 | 按 doc_type 判 | `PUBLISHED_TYPES=(qa_page, regulation)`；`('draft', 'notice_internal', 'attachment_internal')` → internal | qa_page 45 + regulation 26 |
| L3 | 密级判据 | 只认显式元数据（clearance/sensitivity/classification、published=false、overrides.json）；**不从标题/正文猜** | public 71 篇 |
| L4 | 部门只给非 public | public → `department=""`；非 public 取 overrides/元数据，缺失留空并告警 | public 挂部门 0 条 |
| L5 | 未打标拒收 | `validate_acl.py`：缺字段/未知密级/编造 doc_id/未覆盖 → exit 1 | 0 篇拒收 |
| L6 | 夹具不占真实 id | `synth-*` 前缀 + 标题「（合成·仅夹具）」+ `validate_acl.py --fixture` 反查 | 2 条合规 |

## 三、标注分布

| 密级 | 真实语料 | 合成样本 | 合计 |
|---|---|---|---|
| `public` | 71 | 0 | 71 |
| `internal` | 0 | 0 | 0 |
| `sensitive` | 0 | 1 | 1 |
| `secret` | 0 | 1 | 1 |

部门：真实语料 **71 篇部门空**（100%），合成样本 2 条有部门（synth-secret-audit-01→audit, synth-sens-housing-01→housing）。

## 四、部门映射表

### 4.1 真实语料：站点 → 主办单位（**展示字段**，不进 ACL、不参与判权）

| 站点（语料 `site` 字段） | 主办单位（取 `site` 前缀） | host | 篇数 | 候选 ACL 部门 |
|---|---|---|---|---|
| 荆州市人民政府网站·E线问答（政策问答库） | 荆州市人民政府网站 | www.jingzhou.gov.cn | 15 | （空） |
| 兰陵县人民政府网站·政策问答平台 | 兰陵县人民政府网站 | lanling.gov.cn | 12 | （空） |
| 中国政府网 | 中国政府网 | www.gov.cn | 9 | （空） |
| 蒙阴县人民政府网站·政策问答库 | 蒙阴县人民政府网站 | www.mengyin.gov.cn | 8 | （空） |
| 商河县人民政府网站·政策问答 | 商河县人民政府网站 | www.shanghe.gov.cn | 5 | （空） |
| 河源市自然资源局·一问一答 | 河源市自然资源局 | www.heyuan.gov.cn | 4 | （空） |
| 潜江市人民政府（转载省级文件） | 潜江市人民政府（转载省级文件） | jyh.hubei.gov.cn | 2 | （空） |
| 兰陵县人民政府 | 兰陵县人民政府 | www.lanling.gov.cn | 2 | （空） |
| 含山县人民政府网站·回应关切（县民政局） | 含山县人民政府网站 | www.ahhs.gov.cn | 1 | （空） |
| 贵州省人大网（转载新华社受权发布） | 贵州省人大网（转载新华社受权发布） | www.gzrd.gov.cn | 1 | （空） |
| 中国人大网 | 中国人大网 | www.npc.gov.cn | 1 | （空） |
| 中华人民共和国住房和城乡建设部 | 中华人民共和国住房和城乡建设部 | www.mohurd.gov.cn | 1 | （空） |
| 国家税务总局政策法规库 | 国家税务总局政策法规库 | fgk.chinatax.gov.cn | 1 | （空） |
| 随县人民政府 | 随县人民政府 | www.zgsuixian.gov.cn | 1 | （空） |
| 宜昌市西陵区人民政府（转载省民政厅文件） | 宜昌市西陵区人民政府（转载省民政厅文件） | xialuqu.gov.cn | 1 | （空） |
| 荆州市政务公开平台 | 荆州市政务公开平台 | zw.jingzhou.gov.cn | 1 | （空） |
| 荆州市农业农村局（转载市政府文件） | 荆州市农业农村局（转载市政府文件） | nyj.jingzhou.gov.cn | 1 | （空） |
| 山东省政策文件库 | 山东省政策文件库 | gb.shandong.gov.cn | 1 | （空） |
| 临沂临港经济开发区（转载市政府文件） | 临沂临港经济开发区（转载市政府文件） | www.lylgkfq.gov.cn | 1 | （空） |
| 山东省自然资源厅 | 山东省自然资源厅 | dnr.shandong.gov.cn | 1 | （空） |
| 靖远县人民政府 | 靖远县人民政府 | www.jingyuan.gov.cn | 1 | （空） |
| 玉门市人民政府 | 玉门市人民政府 | www.yumen.gov.cn | 1 | （空） |

### 4.2 非 public 文档：ACL 实际使用的部门映射

| doc_id | 密级 | department | 说明 |
|---|---|---|---|
| `synth-secret-audit-01` | secret | `audit` | 合成夹具，用于越权回归（真实语料里不存在） |
| `synth-sens-housing-01` | sensitive | `housing` | 合成夹具，用于越权回归（真实语料里不存在） |
| （真实语料） | public | （空） | 按 L4：公开页部门一律留空 |

### 4.3 备查：主题 → 部门 id（**仅**将来真有内部文档时参考，本轮不写库）

| 主题关键词 | 部门 id |
|---|---|
| 医保|医疗保险|生育保险|医疗|门诊|住院|药品 | `health` |
| 养老保险|退休|社保|社会保险|就业|培训补贴|工伤|失业保险|劳动 | `hrss` |
| 公积金|维修资金|住房|电梯|小区|物业|保障房|租赁 | `housing` |
| 户口|居住证|身份证|驾照|交通|驾驶证|出入境|护照 | `police` |
| 婚姻|离婚|低保|高龄|残疾|救助|殡葬|收养 | `civil` |
| 入学|教育|学校|高考|幼儿园|教师 | `education` |
| 税|发票|纳税|个体工商户 | `tax` |
| 不动产|宅基地|自建房|土地|登记|规划 | `natural_resources` |
| 灾害|应急|消防|安全事故|防汛 | `emergency` |
| 环境|污染|生态|排污 | `ecology` |

> 为什么公开页不挂部门：Spec §三 实测（`_wp10_acl/evidence/labeling-impact.md` V1）「全量 public + 按主题挂部门」在 clerk/housing 下让 **57/73 条 query 被跨部门规则拦掉、17 条一条不剩**；本轮复核见 `evidence/impact-0drop.md`。

## 五、每篇依据（71 篇）

> 每行都是同一套判据的实例化：L1 站点、L2 类型、L3 抓取证据（可公开访问）+ 无未公开标记 → public；L4 部门留空。完整长理由见 `candidate_acl_rationale.jsonl`。

| doc_id | doc_type | host | 密级 | 部门 | 依据 |
|---|---|---|---|---|---|
| qa-001 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:24（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-002 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:25（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-003 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:25（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-004 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:26（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-005 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:27（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-006 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:28（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-007 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:28（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-008 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:29（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-009 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:30（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-010 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:31（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-011 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:32（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-012 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:32（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-013 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:33（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-014 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:34（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-015 | qa_page | www.jingzhou.gov.cn | public | （空） | L1 `www.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:35（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-016 | qa_page | www.heyuan.gov.cn | public | （空） | L1 `www.heyuan.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:36（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-017 | qa_page | www.heyuan.gov.cn | public | （空） | L1 `www.heyuan.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:36（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-018 | qa_page | www.heyuan.gov.cn | public | （空） | L1 `www.heyuan.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:36（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-019 | qa_page | www.heyuan.gov.cn | public | （空） | L1 `www.heyuan.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:37（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-020 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:38（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-021 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:38（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-022 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:39（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-023 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:40（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-024 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:41（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-025 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:41（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-026 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:42（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-027 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:43（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-028 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:44（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-029 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:45（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-030 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:45（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-031 | qa_page | lanling.gov.cn | public | （空） | L1 `lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:46（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-032 | qa_page | www.mengyin.gov.cn | public | （空） | L1 `www.mengyin.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:47（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-033 | qa_page | www.mengyin.gov.cn | public | （空） | L1 `www.mengyin.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:47（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-034 | qa_page | www.mengyin.gov.cn | public | （空） | L1 `www.mengyin.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:48（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-035 | qa_page | www.mengyin.gov.cn | public | （空） | L1 `www.mengyin.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:49（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-036 | qa_page | www.mengyin.gov.cn | public | （空） | L1 `www.mengyin.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:49（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-037 | qa_page | www.mengyin.gov.cn | public | （空） | L1 `www.mengyin.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:50（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-038 | qa_page | www.mengyin.gov.cn | public | （空） | L1 `www.mengyin.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:51（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-039 | qa_page | www.mengyin.gov.cn | public | （空） | L1 `www.mengyin.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:52（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-040 | qa_page | www.shanghe.gov.cn | public | （空） | L1 `www.shanghe.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:53（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-041 | qa_page | www.shanghe.gov.cn | public | （空） | L1 `www.shanghe.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:53（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-042 | qa_page | www.shanghe.gov.cn | public | （空） | L1 `www.shanghe.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:54（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-043 | qa_page | www.shanghe.gov.cn | public | （空） | L1 `www.shanghe.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:54（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-044 | qa_page | www.shanghe.gov.cn | public | （空） | L1 `www.shanghe.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:55（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| qa-045 | qa_page | www.ahhs.gov.cn | public | （空） | L1 `www.ahhs.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=qa_page` 属已发布类型；L3 抓取于 2026-11-29T08:27:56（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-001 | regulation | www.gzrd.gov.cn | public | （空） | L1 `www.gzrd.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:32:48（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-002 | regulation | www.npc.gov.cn | public | （空） | L1 `www.npc.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:24（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-003 | regulation | www.mohurd.gov.cn | public | （空） | L1 `www.mohurd.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:24（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-004 | regulation | www.gov.cn | public | （空） | L1 `www.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:24（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-005 | regulation | www.gov.cn | public | （空） | L1 `www.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:24（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-006 | regulation | www.gov.cn | public | （空） | L1 `www.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:25（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-007 | regulation | fgk.chinatax.gov.cn | public | （空） | L1 `fgk.chinatax.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:33:17（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-008 | regulation | www.gov.cn | public | （空） | L1 `www.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:26（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-009 | regulation | www.gov.cn | public | （空） | L1 `www.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:27（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-010 | regulation | www.gov.cn | public | （空） | L1 `www.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:28（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-011 | regulation | www.gov.cn | public | （空） | L1 `www.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:28（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-012 | regulation | www.gov.cn | public | （空） | L1 `www.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:29（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-013 | regulation | www.gov.cn | public | （空） | L1 `www.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:30（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-014 | regulation | jyh.hubei.gov.cn | public | （空） | L1 `jyh.hubei.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:32:49（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-015 | regulation | www.zgsuixian.gov.cn | public | （空） | L1 `www.zgsuixian.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:32:49（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-016 | regulation | xialuqu.gov.cn | public | （空） | L1 `xialuqu.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:33:58（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-017 | regulation | jyh.hubei.gov.cn | public | （空） | L1 `jyh.hubei.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:32:49（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-018 | regulation | zw.jingzhou.gov.cn | public | （空） | L1 `zw.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:32:49（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-019 | regulation | nyj.jingzhou.gov.cn | public | （空） | L1 `nyj.jingzhou.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:47（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-020 | regulation | gb.shandong.gov.cn | public | （空） | L1 `gb.shandong.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:33:17（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-022 | regulation | www.lylgkfq.gov.cn | public | （空） | L1 `www.lylgkfq.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:32:51（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-023 | regulation | www.lanling.gov.cn | public | （空） | L1 `www.lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:47（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-024 | regulation | www.lanling.gov.cn | public | （空） | L1 `www.lanling.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:32:50（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-025 | regulation | dnr.shandong.gov.cn | public | （空） | L1 `dnr.shandong.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:48（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-027 | regulation | www.jingyuan.gov.cn | public | （空） | L1 `www.jingyuan.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:48（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |
| reg-028 | regulation | www.yumen.gov.cn | public | （空） | L1 `www.yumen.gov.cn` 命中 `.gov.cn` 政务白名单；L2 `doc_type=regulation` 属已发布类型；L3 抓取于 2026-11-29T08:31:48（页面可公开访问），无未公开数据/涉密标记 → public；L4 部门留空 |

## 六、与既有 ACL 的差异

### 与 `synthetic_acl.jsonl`（5 条，现状夹具）

- 覆盖真实文档：3 条（4% 语料），**其中 3 条改写了真实文档的密级**；其余 2 条是纯合成样本。
- 候选 ACL：覆盖 71/71 篇真实文档（100%），真实文档 0 条被编密级。

| doc_id | 语料标题 | 旧夹具标注 | 候选标注 | 有变化 | 备注 |
|---|---|---|---|---|---|
| qa-001 | 老小区更换电梯能用维修基金吗？ | public/— | public/— | 是 | 旧标题与语料不符 |
| reg-003 | 住宅专项维修资金管理办法 | internal/housing | public/— | 是 |  |
| reg-019 | 荆州市职工基本医疗保险实施办法 | internal/health | public/— | 是 |  |

| 旧夹具 doc_id | 旧标题 | 旧密级/部门 | 新 doc_id | 新标题 | 新密级/部门 | 变更 |
|---|---|---|---|---|---|---|
| reg-secret-1 | 内部审计工作底稿（合成） | secret/audit | synth-secret-audit-01 | 内部审计工作底稿（合成·仅夹具） | secret/audit | 改名进入 `synth-*` 命名空间（L6） |
| reg-sens-1 | 未公开的征收补偿测算方案（合成） | sensitive/housing | synth-sens-housing-01 | 未公开的征收补偿测算方案（合成·仅夹具） | sensitive/housing | 改名进入 `synth-*` 命名空间（L6） |

### 与 `eval_acl.jsonl`（73 条，评测基线）

- 行级：**73 行 vs 73 行**，逐行对象比较 `完全一致`。
- sha256：候选 `58ce6c29d46bee0b` / 基线 `58ce6c29d46bee0b`（相同）。
- 含义：本轮**从规则重新生成**的候选与 lead 已裁决落地的评测基线逐字节一致 —— 说明 L1–L6 这套判据可以自动复现人工/半人工的结论，不需要再手工挑 id。

## 七、校验器（L5 拒收）

- 候选 ACL：**通过**（0 error / 2 warning；另发现历史夹具 L6 违规 3 条，未阻断）。
  - `E_FIXTURE` qa-001：L6 违规：夹具第 1 行占用真实 doc_id（标题 '住宅专项维修资金管理办法问答'），会改写真实文档的密级
  - `E_FIXTURE` reg-003：L6 违规：夹具第 2 行占用真实 doc_id（标题 '住宅专项维修资金管理办法'），会改写真实文档的密级
  - `E_FIXTURE` reg-019：L6 违规：夹具第 3 行占用真实 doc_id（标题 '荆州市职工基本医疗保险实施办法'），会改写真实文档的密级

- 校验器自检：**11/11 通过**（反例必须 exit≠0、正例必须 exit=0）：

| 用例 | 期望 | 实际 | 结果 |
|---|---|---|---|
| `missing_field` | error E_FIELD | error ['E_FIELD']（rc=1） | PASS |
| `unknown_clearance` | error E_CLEARANCE | error ['E_CLEARANCE', 'E_REAL_PUB']（rc=1） | PASS |
| `fabricated_doc_id` | error E_FABRICATED | error ['E_FABRICATED']（rc=1） | PASS |
| `public_with_department` | error E_L4 | error ['E_L4', 'E_REAL_PUB']（rc=1） | PASS |
| `real_doc_internal` | error E_REAL_PUB | error ['E_REAL_PUB']（rc=1） | PASS |
| `synth_without_marker` | error E_SYNTH_TITLE | error ['E_SYNTH_TITLE']（rc=1） | PASS |
| `duplicate_id` | error E_DUP | error ['E_DUP']（rc=1） | PASS |
| `empty_title` | error E_EMPTY | error ['E_EMPTY']（rc=1） | PASS |
| `positive_real_public` | pass | pass（rc=0） | PASS |
| `fixture_borrow_real_id` | error E_FIXTURE | error ['E_FABRICATED', 'E_FIXTURE', 'E_REAL_PUB']（rc=1） | PASS |
| `coverage_gap` | error E_COVERAGE | error ['E_COVERAGE']（rc=1） | PASS |

## 八、影响面（0 丢弃核对，离线 CPU）

- 用产品同一条检索臂（`arm_lightrag`，本地库 + 本地 bge-small，mode=`naive`，0 次 LLM、不联网、不占 GPU）对 73 条 S1 query 取原始结果，冻结在 `evidence/raw-retrieval.jsonl`；再用产品同一套 `resolve_doc_acl` + `filter_results` 判权。
- 候选 ACL：clerk/housing/internal → 丢弃 **0** 条（影响 0 条，丢光 0）；admin/-/secret → 丢弃 **0** 条。
- 与 `eval_acl.jsonl` 逐条决策：`完全一致`（差异 item：无）。
- 对照：现状夹具 `synthetic_acl.jsonl` 在同一批 query 上仍丢 **13** 条 / 影响 7 条 / 丢光 2 条（3 条占用真实 id 的夹具所致）。

## 九、复核命令

```bash
cd C:/Users/ASUS/Desktop/agent开发项目/s3-eval

# 1) 重新生成候选 + 自检（只读语料；--dry-run 不落盘）
python _wp11_acl_label/label_acl.py

# 2) 校验器：候选必须 exit 0；自检 11 例必须全 PASS
python _wp11_acl_label/validate_acl.py _wp11_acl_label/candidate_acl.jsonl \
  --corpus _cache/s1kb/corpus.jsonl --fixture _wp3_e194/index/synthetic_acl.jsonl \
  --require-coverage --expect-real-public
python _wp11_acl_label/validate_acl.py --self-test --corpus _cache/s1kb/corpus.jsonl \
  --fixture _wp3_e194/index/synthetic_acl.jsonl

# 3) 影响面 0 丢弃（离线 CPU；--replay 复用冻结结果，不跑模型）
python _wp11_acl_label/impact_0drop.py --replay

# 4) 重新渲染本报告
python _wp11_acl_label/make_report.py
```

## 十、边界声明

- 本轮**只产候选**：不激活任何 ACL、不改 `_cache/s1kb`、`_wp3_e194`、`_wp10_acl` 的既有文件；
- 真实语料**一律 public**，没有任何一篇被「猜」密级或部门（`reg-019` 的历史误标已由规则杜绝）；
- `public` 不等于「可以随便引用」：密级只管可见性，引用仍走 `citation_whitelist`；
- `overrides.json` 是**唯一**人工改密级的通道（默认不存在），人工定密必须写 reason/by/at。
