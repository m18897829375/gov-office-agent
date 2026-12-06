# W3-2 索引扩编报告（E198 金标重建 · 第二阶段）

生成时间：2026-11-30 22:10（Asia/Shanghai）｜执行：builder 子代理 `index-expand`
工作目录：`C:\Users\ASUS\Desktop\agent开发项目\s3-eval`（项目非 git）

---

## 0. 一句话结论

把 47 条 `needs_corpus_add` 依赖的 **45 个官方文档正文补齐并重建成新索引**后：

- **新增文档 45/45 全部成功，失败 0**（质量门全过，无空壳）；
- **needs 47 条：文件召回 0/47 → 47/47（@1/@3/@5 全中），切片召回 0 → 41/47**；
- **rebuilt 53 条：文件 53/53、切片 49/53，前后逐条不变，回退 0 条**；
- 100 条整体文件召回@3：**53/100（53%）→ 100/100（100%）**，切片召回@5：**49/100 → 90/100**；
- 新索引规模：**2401 块 / 116 篇**（原 2241 块 / 71 篇），向量模式、CPU、零 LLM、零 GPU。

> **边界**：本次只扩语料与索引，**不改评测集、不改金标文件**。`corpus-additions.jsonl`
> 是否并入正式语料（`_cache/s1kb/corpus.jsonl` + `chunks.jsonl`）由 lead 决定；本目录自包含，
> 不并入也不影响原链路。

---

## 1. 任务与输入

| 项 | 值 |
|---|---|
| 金标证据 | `_wp10_gold/citation-evidence.jsonl`，`tier=needs_corpus_add` 共 **56 行 / 47 个 id / 45 个唯一 URL** |
| 页面缓存 | `_wp10_gold/fetched/`（上一轮已抓 45 页 html+txt，snippet 已逐字核过） |
| 评测 query | `_wp10_gold/eval-100-set-v2.jsonl`（只读） |
| 只读基线索引 | `_cache/s1kb/lightrag/`（71 篇 / 2241 块）；验证时**拷贝**到 `_wp10_index/index-old/lightrag` 读 |
| 金标分档 | rebuilt 53 条 / needs_corpus_add 47 条 / unanswerable 0 |

口径说明：`citation-evidence.jsonl` 有 123 行，但其"档"是**行级**（rebuilt 67 行 / needs 56 行）；
按 **id 级**判定为 **53 rebuilt + 47 needs**（一个 id 的多条引用要么全 rebuilt、要么全 needs，
本批无混合），与 lead 给的 53/47 一致。**本报告分母一律用 id 级（53/47/100）。**

---

## 2. 语料扩编（第 1 步）

### 2.1 抓取与去重

- 45 个 URL 去重成 **45 篇文档**（一个 URL 一文档；3 个 URL 各被 2~3 个 id 共用，如无锡 `4758958.shtml` 覆盖 0059/0060/0061）。
- **44 篇直接复用** `_wp10_gold/fetched/` 缓存（不重复打扰官方站）；
- **1 篇现场抓取**：`https://www.gov.cn/gongbao/content/2008/content_1107604.htm`
  （《中华人民共和国劳动合同法实施条例》全文，中国政府网·国务院公报），
  限速 ≥0.5 s/站，原文 + 元数据落 `_wp10_index/fetched-new/`，抓取记录 `additions-fetch.log.jsonl`；
- **失败 0 篇，缺 0 篇**。

### 2.2 正文抽取口径

- HTML → 文本流（复用 `_cache/s1kb/kbtext.lines_of`，与正式语料同一套解码/断行）；
- 用金标 `quote` 作锚点定位正文段：标题行 → 尾部导航（`返回首页`/`扫一扫在手机打开当前页面`/`国内政府网站导航`/`关联文章`…）之间；
- 剥掉页面 chrome：发布时间/信息来源/打印/分享/字体大小/无障碍/面包屑/域名条/站点名（复用 `build_corpus.drop_chrome` 的 chrome 词表并扩充 20 余条站点导航词）；
- 标题以页面 `ArticleTitle`/`og:title` 优先，退 `<title>`；正文首行固定放标题。

### 2.3 质量门（三条全过才 `completed`）

| 门 | 阈值 | 结果 |
|---|---|---|
| 正文字数 | ≥200 字（去空白后 ≥150） | **45/45 通过**（最短 217 字，最长 4584 字，合计 46,779 字） |
| snippet 逐字命中 | gold `quote` 去空白归一后为正文子串 | **45/45 通过**（56 条 evidence quote 全部命中） |
| 标题/URL 对得上 | `<title>` 与金标 `file` 归一后一致/互含（≥0.85）；host 必须 `*.gov.cn`，且页面 meta `Url`/canonical 与 source_url 一致（相对路径已归一） | **45/45 通过**（44 篇 1.0；1 篇 0.9，见 6.4） |

产出 `_wp10_index/corpus-additions.jsonl`：45 行，字段
`doc_id / doc_type / title / url / source / parse_status / text / text_sha256 / added_by`
（另附质检字段 `chars / chars_nows / evidence_ids / evidence_rows / replaces_titles / page_substitute_all / title_check / url_check / quote_hits / quote_total / line_span`）。
`additions-failures.jsonl` **为空文件**（0 条失败）。

### 2.4 45 篇清单（doc_id 按 URL 排序分配）

| doc_id | 标题（页面 ArticleTitle/&lt;title&gt;，超 60 字截断） | 类型 | 字数 | 来源 | 依赖 evidence id |
|---|---|---|---|---|---|
| w10-001 | 【高频事项】【政策问答】：《兰陵县人民政府重大行政决策程序规定》中公众如何参与？ | qa_page | 1239 | 缓存复用 | s1-prop-0026 |
| w10-002 | 【高频事项】【政策问答】：《兰陵县人民政府重大行政决策程序规定》中决策执行、监督和法律责任如何？ | qa_page | 1454 | 缓存复用 | s1-prop-0016 |
| w10-003 | 政策问答：《兰陵县县属国有企业重大事项管理办法》的重大事项内容是什么？ | qa_page | 1235 | 缓存复用 | s1-prop-0025 |
| w10-004 | 政策问答：《兰陵县县属国有独资公司监事会管理暂行办法》中监事会的职责是什么？ | qa_page | 1248 | 缓存复用 | s1-prop-0017 |
| w10-005 | 【高频事项】【政策问答】：文化产业赋能乡村振兴新路径主要包括哪几个方面？ | qa_page | 1241 | 缓存复用 | s1-prop-0024 |
| w10-006 | 【高频事项】【政策问答】：《2022年食品安全监管工作实施计划》中的食品生产企业整治有什么目标任务？ | qa_page | 1062 | 缓存复用 | s1-prop-0021 |
| w10-007 | 【高频事项】【政策问答】：《兰陵县全国基层中医药工作示范县创建工作实施方案》主要任务是什么？ | qa_page | 1666 | 缓存复用 | s1-prop-0015 |
| w10-008 | 请问教师资格证认定需要什么条件？流程是怎样的？需要提交哪些资料？ | qa_page | 1005 | 缓存复用 | s1-real-0072 |
| w10-009 | 我的孩子因身体原因需要延缓入学或者休学，请问我要准备哪些材料？有什么样的流程？ | qa_page | 505 | 缓存复用 | s1-real-0068 |
| w10-010 | “福彩圆梦·孤儿助学工程”发放程序是怎样？ | qa_page | 537 | 缓存复用 | s1-real-0066 |
| w10-011 | 请问如何在线预约婚姻登记? | qa_page | 887 | 缓存复用 | s1-real-0065 |
| w10-012 | 特困人员救助供养国家层面的现行政策依据有哪些？ | qa_page | 303 | 缓存复用 | s1-real-0064 |
| w10-013 | 企业职工到底多少岁可以退休？ | qa_page | 346 | 缓存复用 | s1-real-0063 |
| w10-014 | 职工医保个人账户可以给家人使用吗？ | qa_page | 545 | 缓存复用 | s1-real-0067 |
| w10-015 | 新的城乡居民医保政策调整后主要有哪些变化？ | qa_page | 725 | 缓存复用 | s1-prop-0006 |
| w10-016 | 对城市范围内违规噪声污染的处罚？ | qa_page | 485 | 缓存复用 | s1-prop-0008 |
| w10-017 | 对于推动《全国固定资产投资项目代码编码规范》国家标准实施，下一步有何考虑？ | qa_page | 658 | 缓存复用 | s1-prop-0007 |
| w10-018 | 一问一答——不动产抵押篇 | qa_page | 843 | 缓存复用 | s1-prop-0020 |
| w10-019 | 一问一答——档案查询篇 | qa_page | 1244 | 缓存复用 | s1-prop-0019 |
| w10-020 | 一问一答——“跨域通办”篇 | qa_page | 1642 | 缓存复用 | s1-prop-0018 |
| w10-021 | 铁路对未满14周岁的儿童，购票乘车是如何规定的？ | qa_page | 217 | 缓存复用 | s1-real-0055 |
| w10-022 | 公积金办理住房贷款借款人需要什么材料？ | qa_page | 1729 | 缓存复用 | s1-prop-0009 |
| w10-023 | 个人首次购买住房，面积为120平米以上，契税税率是多少？ | qa_page | 363 | 缓存复用 | s1-real-0058 |
| w10-024 | 我把房子挂在网上做民宿，为什么每个月需要缴纳个人所得税？这税是怎么算的？ | qa_page | 425 | 缓存复用 | s1-real-0057 |
| w10-025 | 生育保险可以报销哪些费用？具体怎么保障? | qa_page | 233 | 缓存复用 | s1-real-0056 |
| w10-026 | 参加居民医保后有什么待遇？ | qa_page | 1239 | 缓存复用 | s1-prop-0011 |
| w10-027 | 2024年医保缴费方式是什么？ | qa_page | 473 | 缓存复用 | s1-prop-0010 |
| w10-028 | 蒙阴县粮食应急响应措施有哪些？ | qa_page | 1584 | 缓存复用 | s1-prop-0013 |
| w10-029 | 【文字】2022年冬季普通高中学业水平合格考试有什么注意事项吗？ | qa_page | 2890 | 缓存复用 | s1-prop-0012 |
| w10-030 | 【文字】如何做好2022年下半年高等教育自学考试毕业申报？ | qa_page | 1092 | 缓存复用 | s1-prop-0027 |
| w10-031 | 什么是洪水防御Ⅳ级、Ⅲ级、Ⅱ级、Ⅰ级应急响应？ | qa_page | 1305 | 缓存复用 | s1-prop-0014 |
| w10-032 | 济南市商河县人民政府 - 政策问答详情页 | qa_page | 458 | 缓存复用 | s1-prop-0022 |
| w10-033 | 济南市商河县人民政府 - 政策问答详情页 | qa_page | 447 | 缓存复用 | s1-prop-0023 |
| w10-034 | 《关于支持各类人才在锡发展给予购房补贴的通知》相关问题的答疑 | qa_page | 2528 | 缓存复用 | s1-real-0062 |
| w10-035 | 《关于支持市区基本居住需求家庭改善住房条件的通知》相关问题的答疑 | qa_page | 3018 | 缓存复用 | s1-real-0059, s1-real-0060, s1-real-0061 |
| w10-036 | 公民的民族成份如何确认登记? | qa_page | 311 | 缓存复用 | s1-real-0071 |
| w10-037 | 申办民办职业培训机构需要哪些条件？ | qa_page | 801 | 缓存复用 | s1-real-0070 |
| w10-038 | 问：办理企业职工养老保险退休需要满足什么条件？ | qa_page | 512 | 缓存复用 | s1-real-0069 |
| w10-039 | 《关于进一步做好涉企不动产登记服务有关工作的通知》政策问答 | qa_page | 1147 | 缓存复用 | s1-real-0073 |
| w10-040 | 中华人民共和国国务院令（第535号） 中华人民共和国劳动合同法实施条例__2008年第28号国务院公报_中国政府网 | regulation | 4584 | **现场抓取** | s1-real-0054 |
| w10-041 | 【E线问答】新建商品房办证需准备哪些资料？ | qa_page | 393 | 缓存复用 | s1-prop-0004 |
| w10-042 | 购买时怎么查看电动自行车是否“合标”？ | qa_page | 708 | 缓存复用 | s1-prop-0001 |
| w10-043 | 电动自行车新规施行后，什么情况下可以上路行驶？ | qa_page | 441 | 缓存复用 | s1-prop-0003 |
| w10-044 | 外省户籍子女如何参加荆州高考？ | qa_page | 358 | 缓存复用 | s1-prop-0005 |
| w10-045 | 无房证明在哪里开？ | qa_page | 653 | 缓存复用 | s1-prop-0002 |

> 表中 evidence id 为"至少覆盖其一"；完整 `URL ↔ doc_id ↔ evidence ids` 映射见
> `additions-manifest.json`，逐条明细见 `verify/details-additions.md`。

---

## 3. 索引重建（第 2 步）

### 3.1 口径（严格复用现有 builder）

`_wp10_index/build_index.py` 是 `_cache/s1kb/build_vdb.py` 的**参数化副本**，只换产物目录：

- LightRAG 1.5.8，**仅向量模式**（图谱关闭，0 次 LLM 调用）；
- embedding = 本地 `BAAI/bge-small-zh-v1.5`，**512 维，CPU**，`normalize_embeddings=True`，batch 32；
- 元数据随块写入 `text_chunks` + `chunks_vdb`，并落 sidecar `_chunk_meta.jsonl`（`chunk_id/text/doc_id/title/source_url/doc_type/seq`）；
- 切块复用 `build_corpus.py` 的 `qa_chunks` / `reg_chunks` / `drop_chrome`：
  - 45 篇中 **1 篇法规**（w10-040）按「第X条」切，**44 篇问答页**按「问/答」自然段切；
  - **唯一补充**：问答页若出现 >820 字的整块（原 71 篇 qa 块最大 820 字，没有这种长页），按
    `build_corpus.split_long(target=550, hard=750)` 句号滑窗再切，避免单块超 bge 512 token 截断。
    该补充只作用于**新增文档**，原 2241 块一字未动。

### 3.2 规模对比

| 指标 | 原索引 | 新索引 | 变化 |
|---|---|---|---|
| 文档 | 71 | **116** | +45 |
| 块 | 2241 | **2401** | +160 |
| 块文字量（chunk 字符） | 377,879 | **424,394** | +46,515 |
| 块 tokens（LightRAG tokenizer） | 285,047 | **318,758** | +33,711 |
| 嵌入耗时（CPU） | 97.5 s | **94.3 s** | — |
| 工作目录 | `_cache/s1kb/lightrag` | **`_wp10_index/index/lightrag`** | 新目录，原目录未动 |
| 模式 | vector_only | vector_only | 一致 |

产物：

```
_wp10_index/
  corpus-additions.jsonl            45 篇新增正文（含 sha256）
  additions-manifest.json           45 URL ↔ doc_id ↔ 47 evidence ids 映射 + 统计
  additions-failures.jsonl          0 行（空）
  additions-fetch.log.jsonl         现场抓取记录（1 条：gov.cn）
  fetched-new/                      现场抓取的 html + 元数据
  index/
    lightrag/                       新索引（LightRAG 工作目录，含 vdb_chunks.json / kv_store_text_chunks.json / _chunk_meta.jsonl）
    chunks-combined.jsonl           2401 块（原 2241 + 新增 160）
    corpus-combined.jsonl           116 篇
    _build_stats.json               规模/耗时/逐篇新增块数
  index-old/lightrag/               原索引的只读拷贝（仅用于对照，原始目录未读改写）
```

### 3.3 产物自检

- `vdb_chunks.json` 11.6 MB（2401 条）、`kv_store_text_chunks.json` 2.6 MB、sidecar 2401 行，三者条数一致；
- `index/_build_stats.json`：`chunks=2401 docs=116 chunks_added=160 elapsed_s=94.4 calls_llm=0`。

---

## 4. 召回验证（第 3–4 步，不占 GPU）

### 4.1 协议（新旧完全同口径，只有索引不同）

- 检索：LightRAG `mode=naive`（图谱为空，等价历史基线），`top_k = chunk_top_k = 20`，`enable_rerank=False`；
- query 侧加 bge 检索指令「为这个句子生成表示以用于检索相关文章：」（与 `rag_arms/arm_lightrag.py` 一致）；
- 相似度：`chunks_vdb` 返回序（余弦降序）；
- **金标文件命中**：召回块的 `doc_id` ∈ 该条 evidence 的 doc_id（rebuilt）
  或 = `additions-manifest` 映射的 `w10-xxx`（needs）；
- **金标切片命中**：召回块原文按「去空白归一」包含该条 evidence 的 `quote`（子串）；
- 100 条 query 全跑，`@k` 取 k=1/3/5；原始 top-20 逐条落盘（含块原文），可复核。

复跑：`verify_recall.py --store ... --tag old|new`（见 7）。

### 4.2 前后对比总表

| 档 | n | 文件@1 | 文件@3 | 文件@5 | 切片@1 | 切片@3 | 切片@5 |
|---|---|---|---|---|---|---|---|
| **rebuilt** | 53 | 39 → **39** | 53 → **53** | 53 → **53** | 36 → **36** | 46 → **46** | 49 → **49** |
| **needs_corpus_add** | 47 | 0 → **47** | 0 → **47** | 0 → **47** | 0 → **38** | 0 → **41** | 0 → **41** |
| **合计** | 100 | 39 → **86** | 53 → **100** | 53 → **100** | 36 → **74** | 46 → **87** | 49 → **90** |

- **文件召回@3：53/100（53.0%）→ 100/100（100%）**；
- **切片召回@5：49/100（49%）→ 90/100（90%）**；
- 与 E198 旧基线（"0/27 候选、9/16 切片"）方向一致：needs 档在旧索引里**结构上就是 0**
  （文档根本不在库里）；本次分母改为 id 级 47 条，故显示 0/47。

### 4.3 needs 47 条：由 0 到全中

- **文件级 47/47 且全部落在 rank 1**（@1 也是 47）；
- 切片级 41/47（38 条 rank 1）；未命中的 6 条见 4.5，全部是**切块粒度**问题，不是语料问题；
- 逐条明细：`verify/details-needs.md`（含 query、金标 doc、前后 @3/@5、首命中位次）。

> 说明：needs 档大多是"官方问答页"，**页面标题就是评测问题本身**，所以文件级 rank 1 属于预期
> （不是模型变强，而是"该有的文档终于进库了"）。真正有区分度的是切片级 41/47。

### 4.4 rebuilt 53 条：防回退（关键）

- 逐条比对 `verify/compare.json` 的 `rebuilt_regressions`：**0 条**；
- 文件@1/@3/@5、切片@1/@3/@5 **六个指标全部原地不动**（39/53/53、36/46/49）；
- 首命中位次也没有任何一条变差（`details-rebuilt.md` 里 `前→后` 两列全部相同）。
- 结论：**新增 45 篇没有把任何一条原本能召回的金标挤下去**。原因：needs 新文档与原金标
  语义空间分离（多为外地政策问答），且原 rebuilt 命中多在中高位次（39 条 rank 1 之外是原本就
  在 2–5 位），新增块未形成系统性挤压。

### 4.5 切片级未命中的 6 条（如实报告）

| id | 金标 doc | 症状 | 诊断 |
|---|---|---|---|
| s1-prop-0009 | w10-022 | quote 在整篇正文里，但 top-20 无**单块**包含完整 quote | 跨块：公积金材料清单被「问/答」切块切成两段（111 字 quote） |
| s1-prop-0011 | w10-026 | 同上 | 跨块：医保待遇条目被切成两段（113 字 quote） |
| s1-prop-0026 | w10-001 | 同上 | 跨块：民意调查条款与其下一句被切开（138 字 quote） |
| s1-real-0068 | w10-009 | 同上 | 跨块：休学流程两句被切开（72 字 quote） |
| s1-prop-0016 | w10-002 | quote 完整落在单块，但该块 **rank 13** | 排名：同页 9 个小节，第「九、」节被同页其他节挤到 13 位 |
| s1-prop-0025 | w10-003 | quote 完整落在单块，但该块 **rank 6** | 排名：第「（四）」条恰在 top-5 之外一格 |

处置建议（留给 lead）：这 6 条**不影响文件级召回**；若要消掉，两条路——
(a) 切块时对"问/答整段"不切（会与旧语料口径不一致，需重跑全量索引）；
(b) 切片级指标改成"同文档任一块包含 quote 的 80% 以上"（改评测口径，需 lead 批准）。
本报告**不做**上述任何一项。

---

## 5. 交付物清单

| 路径 | 内容 |
|---|---|
| `_wp10_index/corpus-additions.jsonl` | **45 篇新增正文**（含 sha256、质检字段） |
| `_wp10_index/additions-manifest.json` | 45 URL ↔ doc_id ↔ evidence ids 映射 |
| `_wp10_index/additions-failures.jsonl` | 失败清单（**空**） |
| `_wp10_index/additions-fetch.log.jsonl` `fetched-new/` | 现场抓取记录与原文（1 篇 gov.cn） |
| `_wp10_index/index/` | **新索引**：`lightrag/` + `chunks-combined.jsonl` + `corpus-combined.jsonl` + `_build_stats.json` |
| `_wp10_index/index-old/lightrag/` | 原索引只读拷贝（对照用） |
| `_wp10_index/verify/` | 验证原始输出：`recall-old.jsonl`、`recall-new.jsonl`（各 100 条 × top-20 含块原文）、`summary-old.json`、`summary-new.json`、`compare.json`、`compare.md`、`details-needs.md`、`details-rebuilt.md`、`details-additions.md`、`details-diagnostics.json` |
| `_wp10_index/build_additions.py` `build_index.py` `verify_recall.py` `compare_recall.py` `analyze_details.py` | 全链路可复跑脚本 |
| `_wp10_index/PAUSE.md` | 本次被要求暂停时的进度交接（重活实际已完成） |

---

## 6. 事实与限制（需要 lead 知道的）

### 6.1 本次**没有**做的事

- 没有改 `_cache/s1kb/`（语料/索引/block 文件）、没有改 `_wp3_e194/`、没有改
  `_wp10_gold/eval-100-set-v2.jsonl`；没有新建评测集；没有改金标任何字段；
- 没有把 `corpus-additions` 并入正式语料（该动作会改正式库，属于 lead 决策）；
- 没有占 GPU（`device="cpu"`），没有跑生成式评测，只做向量召回统计。

**唯一副作用（如实说明）**：Python 导入在 `_cache/s1kb/__pycache__/` 更新了 `.pyc` 字节码缓存
（`build_corpus`/`kbtext`，22:01–22:04），**不是数据文件**，删掉也会自动重建；源 `.py`、`corpus.jsonl`、
`chunks.jsonl`、`lightrag/` 内容未被写入。

### 6.2 needs 档的语义限制（评测口径，非本次能定）

56 条 needs 行里 **27 行是 `page_substitute`**：原本要引的**法规原文没取到**，改引了**官方问答页**。
本次补进语料的正是这些官方问答页（16 篇纯替代页）。也就是说：
**这些行的"引用"能召回，但引用对象从法规变成了问答页**。这是否符合评测意图，请 lead 定；
若要补原法规，需要另开一条抓取线（部分原文站已下线，E198 已记录取不到）。

### 6.3 标题泛化的 2 篇

`w10-032`/`w10-033`（商河）页面 `<title>` 是站点模板标题「济南市商河县人民政府 - 政策问答详情页」，
与金标 `file` 一致（因此质量门通过），但检索语义主要靠正文；若要更精确标题，可后续人工改写（不影响本次结论）。

### 6.4 `w10-040` 标题尾巴

gov.cn 公报页 `<title>` 为「中华人民共和国国务院令（第535号） 中华人民共和国劳动合同法实施条例__2008年第28号国务院公报_中国政府网」，
含公报栏目尾巴，`title_check=0.9`（包含关系，未截断），正文 4584 字、39 块，`第十五条` 完整。

### 6.5 与原 builder 的一处**新增口径**（已记录，只在新增文档生效）

问答页单块 >820 字时按 `split_long(550/750)` 再切（见 3.1）。原 2241 块无改动，
因此新旧对比的差异**全部来自新增文档本身**，没有"顺手改老库"的成分。

### 6.6 与 E198 数字的对齐

lead 给的旧基线「0/27 候选、9/16 切片」应来自 E198 的候选/切片口径（分母 27 与 16）。
本报告分母是 **id 级 53/47/100**，故旧索引 needs 显示 0/47、rebuilt 显示 53/53 文件 + 49/53 切片。
两套数字不冲突，**方向一致**：needs 档在旧索引里不可能命中。

---

## 7. 复跑命令

```bash
cd "C:\Users\ASUS\Desktop\agent开发项目\s3-eval"

# 1) 45 篇正文（命中缓存时约 3 秒；缺缓存才联网抓，>=0.5s/站）
python _wp10_index/build_additions.py

# 2) 重建新索引（2401 块，CPU 嵌入约 95 秒；产物只写 _wp10_index/index/）
python _wp10_index/build_index.py

# 3) 召回验证：新索引 + 旧索引（各约 20–30 秒，含加载 bge）
python _wp10_index/verify_recall.py --store _wp10_index/index/lightrag      --tag new
python _wp10_index/verify_recall.py --store _wp10_index/index-old/lightrag --tag old

# 4) 前后对比 + 明细表
python _wp10_index/compare_recall.py
python _wp10_index/analyze_details.py
```

单条快速验证（不写文件，只看 top-3）：

```bash
# 原索引（默认 store）
python rag_arms/arm_lightrag.py "外省户籍子女如何参加荆州高考？"

# 新索引（PowerShell）：用环境变量覆盖工作目录，不改代码、不动原索引
$env:S1KB_LR_STORE = "_wp10_index\index\lightrag"
python rag_arms/arm_lightrag.py "外省户籍子女如何参加荆州高考？"
```

> `arm_lightrag.py` 支持 `S1KB_LR_STORE` 覆盖工作目录，可直接指到新索引做端到端问答，
> 无需改代码、无需动原索引。

---

## 8. 结论

1. **语料补齐可做且做完了**：45/45 篇官方正文进库，0 失败，质量门全过。
2. **needs 档不再是天花板**：47 条从"结构上不可召回"变成**文件 47/47、切片 41/47**。
3. **rebuilt 档零回退**：53 条六个指标逐条不变，新增语料没有挤压既有金标。
4. **53% 的天花板被打通**：100 条文件召回@3 从 53% 到 100%；切片召回@5 从 49% 到 90%，
   剩余 10 条中 6 条是切块粒度、4 条是原有 rebuilt 切片本就未命中。
5. **是否把 `corpus-additions` 并入正式语料、以及 27 条 `page_substitute` 的替代关系是否接受，
   由 lead 决定**；本目录自包含，随时可并入或丢弃，不影响既有产物。
