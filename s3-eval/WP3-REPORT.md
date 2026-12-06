# WP3 检索收口（离线半程）报告

> 日期：2026-11-30　｜　builder 子代理 `rag-retrieval`　｜　工作目录 `s3-eval/`
> 交付物：`_wp3_e194/{recall.md, recall_raw.jsonl, milvus_offline_test.txt, permission_tests.txt, index/, weknora-removal/}`、`S1B-MATERIAL-TABLE.md`、本文件
> 只读约束遵守情况：`harness-v1` 其他文件、`compliance-v1`、`workspace/tasks/experiment-log.md`、`agent-score-*`、`l1-bench-results.json`、`rag-l2-results.json`、`s1-rag-gold.jsonl`、评测集、`_cache/s1kb/`（corpus/chunks/lightrag/milvus）**一律未改**；新结果只落 `_wp3_e194/` 与 `_cache/rerank-e193/`。

## 1. 结论先行（五件事）

| # | 事项 | 结论 | 状态 |
|---|---|---|---|
| 1 | rerank 接入 + 复算法规 grade2 召回 | **接入完成、默认关**；`bge-reranker-base` 在本地 CPU 可跑。法规 pair 召回@3：原 query **62.1% → 58.6%**、改写 **55.2% → 53.4%**（各 −1 个 pair，McNemar p=1.0，**不显著**）；hit@1 改写集 **84.9% → 90.6%**、MRR 0.893 → 0.934。**结论：rerank 没解决法规召回，只把命中排得更前；不能当「已验证生产」** | PASS（数字为负结果，如实呈现） |
| 2 | Milvus 臂 HF 离线开关 bug | **臂内修复并证明**：不设任何外部环境变量 + **子进程硬断网**下 `_load_model()` 成功（512d，0.76 s）；修复前同一场景实测 **336.7 s**（联网重试后才落到缓存），被拦下的 TCP 连接 **6 次**。**Docker daemon 未起 → Milvus 端到端跑不了，已如实标注** | PASS（端到端 N/A） |
| 3 | 权限 / 引用层 | 新 `rag_arms/permission.py`：密级（public/internal/sensitive/secret，与 `gov_harness.models.Clearance` 同名同序）+ 部门过滤 + 引用白名单（R4 口径）+ `decision.made` 审计字段。**50 个断言全过，越权文档在 kept 里 0 命中，正例仍召回** | PASS |
| 4 | S1b 材料补齐（48 条无材料） | 48 条逐条建表：**20 条**拿到官方**文件**材料（≥20 达成），**14 条 / 21 条引用**升级为「文件#条款」（条号逐字核到）。本轮上网新抓 **7** 个官方页（1 个核到条号），**3** 条引用明确找不到（逐条写原因） | PARTIAL（升级条目 14 < 21，见 §5） |
| 5 | 删除 WeKnora 插件 | desktop + web 两个 profile 的 `cordis.patch.yml` / `package.json` 已删（desktop 条目 9→8、bundles 15→14；web 1→0、10→9）；**weknora 残留引用 0**；回滚副本 + diff 在 `_wp3_e194/weknora-removal/`，静态解析全通过 | PASS |

## 2. 一：rerank（证据 `_wp3_e194/recall.md` + `recall_raw.jsonl` + `recall_summary.json`）

**做了什么**：`rag_arms/arm_lightrag.py` 加重排开关（`S1KB_LR_RERANK=1`，**默认 0**，历史产物逐字节可复现）：
向量召回候选池（默认 20 块）→ `bge-reranker-base`（本地 `_cache/rerank-e193/models/`，CPU fp32）→ top-3。
新增 `search_candidates()` 供评测取完整候选池；开启重排时 `score` = sigmoid(重排分)，原余弦留 `vec_score`，并附 `rank_vec` / `rank_rerank`。

**基线可复现性（先证尺子没变）**：用 `_cache/s1kb/l1cache/l1_lightrag.jsonl`（E1–E4 那轮只读落盘）复算 → 原 query 法规 pair 召回@3 = **62.1%（18/29）**、改写 = **55.2%（32/58）**，与 `RAG-BENCH-REPORT.md` 逐位一致；本轮把候选池放宽到 20 后，**向量序 top-3 与历史 top-3 逐条一致 159/159（顺序 + 集合）**。

| 集 | k | 法规 pair 召回（向量序 → 重排） | 法规 pair 命中 | hit@k | MRR |
|---|---|---|---|---|---|
| 原 query（53） | 1 | 6.9% → 3.5% | 2/29 → 1/29 | 100% → 100% | 1.000 → 1.000 |
| 原 query（53） | 3 | **62.1% → 58.6%** | 18/29 → 17/29 | 100% → 100% | 1.000 → 1.000 |
| 原 query（53） | 5 | 69.0% → 65.5% | 20/29 → 19/29 | 100% → 100% | 1.000 → 1.000 |
| 改写（106） | 1 | 10.3% → 10.3% | 6/58 → 6/58 | 84.9% → **90.6%** | 0.849 → 0.906 |
| 改写（106） | 3 | **55.2% → 53.4%** | 32/58 → 31/58 | 94.3% → **97.2%** | 0.893 → 0.934 |
| 改写（106） | 5 | 67.2% → 62.1% | 39/58 → 36/58 | 96.2% → 98.1% | 0.898 → 0.936 |

- **显著性**：pair 级 McNemar（k=3）原集 b=3/c=2、改写 b=3/c=2，双侧 p=1.0；bootstrap 95% CI 原集 [44.8%, 79.3%] vs [41.4%, 75.9%]、改写 [43.1%, 69.0%] vs [39.7%, 67.2%]——**区间大面积重叠，无统计差异**。
- **逐条变化**：159 条中 **115 条 top-3 顺序或集合变化**；法规金标**被挤进 4 条、被挤出 6 条**（明细见 `recall.md` §5，含每条 before/after doc_id）。
- **成本**：p50 **2943.7 ms**、p95 3773.8 ms（比基线 ~170 ms 慢约 17×）。
- **限制**：单模型（只测 bge-reranker-base）、单语料（71 篇 / 2241 块，块长 p50 99 字）、CPU 单机、小样本（29/58 pair），**未重跑 L2**，因此「重排能否提升答案质量」无证据。

## 3. 二：Milvus 臂 HF 离线开关（证据 `_wp3_e194/milvus_offline_test.txt`）

**根因**：`os.environ.setdefault("HF_HUB_OFFLINE","1")` 写在 `from sentence_transformers import …` **之后**；`huggingface_hub` 在 import 时已把该值读进模块常量 `huggingface_hub.constants.HF_HUB_OFFLINE`，HTTP 层（`huggingface_hub/utils/_http.py`）读的正是这个常量 → setdefault 只改 `os.environ`，改不动常量。

**修复（`rag_arms/arm_milvus.py`，三层）**
1. 环境变量设置移到**所有重依赖 import 之前**（模块顶部，仅 stdlib 之后）；
2. 新增 `_force_hf_offline()`：若环境为离线，把 `huggingface_hub.constants.HF_HUB_OFFLINE` 与 `transformers.utils.hub._is_offline_mode` 一并钉住（覆盖「同进程别的模块先 import 了 hub」这一原本必须靠调用方预设 env 才能绕过的场景）；
3. 新增 `_bge_snapshot()`：解析本地 HF 缓存快照，`SentenceTransformer(路径, local_files_only=True)`，正常路径**零联网**。
`health()` 增报 `hf_offline_env` / `hf_offline_constant` / `emb_snapshot`。

**证据**（每个场景独立子进程；父进程把 `HF_HUB_OFFLINE`/`TRANSFORMERS_OFFLINE`/`HF_ENDPOINT`/`HF_HOME` 全部摘掉；前三场景子进程内把 `socket.connect` 换成直接抛 `NETWORK_BLOCKED_BY_TEST`）：

| 场景 | 结果 |
|---|---|
| 修复前（先 import 再 setdefault，断网） | 常量仍是 `False`，**被拦下 TCP 连接 6 次**；完整加载实测 **336.7 s** 才落到缓存 |
| 修复后（不设外部 env，断网） | **成功**，512d，加载 16.4 s（含首次 import） |
| 修复后 + hub 已被别人先 import（断网） | **成功**，512d，加载 **0.76 s** |
| Milvus 服务 | `health.milvus_ok=False`，`MilvusException: Fail connecting to server on 127.0.0.1:19530`；`search_policy` 返回 0 条并如实报错 |
| `S1KB_BM25_ONLY=1` 降级 | 正常返回 3 条（3152 ms），top-3 = 维修资金问答页 + 住宅专项维修资金管理办法×2 |

**未做**：Docker daemon 未起（`docker ps` 报 `dockerDesktopLinuxEngine` 管道不存在），**Milvus 向量检索端到端本轮未验证**；按约束未尝试拉起 Docker Desktop。

## 4. 三：权限 / 引用白名单 / 审计（证据 `_wp3_e194/permission_tests.txt`）

**接口约定**（`rag_arms/permission.py`）
- `Principal(role, department, max_clearance)`，role ∈ {clerk, reviewer, admin}（同 `policy.yaml`），clearance ∈ {public, internal, sensitive, secret}（同 `gov_harness.models.Clearance`）。
- `filter_results(principal, results, acls)` → `{kept, dropped, audit}`；**越权文档只出现在 dropped 与 audit，不出现在 kept**。
- 规则首匹配、与 `policy.yaml` 同名：`deny-secret-any`（secret 一律 deny，任何角色都不放行）→ `clearance_exceeds_max_clearance` → `department_scope`（跨部门仅 admin）→ `allow-search-docs`（clerk/reviewer/admin，side_effect=none）。
- `citation_whitelist(item, principal, acls)`：R4 口径 = 材料 ∪ context ∪ query ∪ required_citations，**再交 ACL**（越权文件即使用户 query 提到也从白名单剔除）；`check_citations()` 把越权引用单列 `out_of_clearance`。
- `audit_event()` 产出 `decision.made` 的 8 个必需字段（`seq/ts/task_id/tool/verdict/reason/matched_rule/policy_fingerprint`，已 import `gov_harness.models.AUDIT_REQUIRED_FIELDS` 逐字段核对），另带 `doc_id/doc_title/source_url/chunk_id/score/clearance/department/principal_*`，可直接 `AuditLog.append(AuditKind.DECISION_MADE, **ev)`。

**测试**：合成 ACL 5 条、合成检索结果 5 条、3 个主体（clerk@housing/internal、reviewer@housing/sensitive、admin/secret）。
- **越权命中 0**：clerk 的 kept = `[qa-001, reg-003]`，`reg-sens-1`（密级）、`reg-secret-1`（secret 红线）、`reg-019`（跨部门）全部被拦，且各自命中预期规则。
- **正例仍召回**：public 与「internal + 本部门」文档保留；admin 可跨部门（secret 仍拒）。
- **引用**：越权文件从白名单剔除、输出里的越权引用进 `out_of_clearance`、白名单外引用进 `ghost`。
- **结果**：50 个断言，**FAIL = 0**。

**生产接入口**：① 三臂 `search_policy()` 返回前挂 `filter_results`；② ACL 由文档入库流程打标（`_wp3_e194/index/synthetic_acl.jsonl` 为合成样例），无标默认 `internal`（fail-closed 方向）；③ 主体来自登录态；④ 每条决策进 `AuditLog`，`policy_fingerprint` 用 `policy_fingerprint('harness-v1/policy/policy.yaml')`（本轮 `sha256:7609fb57b27b0d05`）锁定策略版本。

## 5. 四：S1b 材料补齐（证据 `S1B-MATERIAL-TABLE.md` + `_wp3_e194/index/`）

- 48 条 = 原 53 条里 `input.documents` 为空的条目（另 5 条已有全文材料，不在范围）。逐条状态表见 `S1B-MATERIAL-TABLE.md` §2。
- **计数**：**20 条**有官方**文件**材料（法规全文，含 3 条本轮新抓）；28 条只有官方**问答页**、无可引用文件全文；**14 条 / 21 条引用**升级为「文件#条款」（条号在法规正文里逐字核到，`cite_has_article` 10 条 + `auto_locate` 10 条 + `web_verified` 1 条）。
- **本轮上网新抓 7 个官方页**（`_wp3_e194/index/s1b-corpus-additions.jsonl`）：劳动合同法实施条例（gov.cn 国务院公报，核到第十五条原文）、兰陵县政府重大行政决策程序规定、兰陵县县级教学成果奖励办法、兰陵县残疾预防行动计划、无锡购房资助实施细则、无锡人才购房补贴通知、财税〔2016〕23号。
- **找不到 / 不采（逐条原因见 `s1b-web-finds.json.not_found`）**：农村土地承包法（国家法律法规数据库页面正文由 JS 渲染，HTTP 取回只有标题）、住宅项目规范 GB55038-2025（只找到宿迁住建局转载 PDF，不冒充原发）、临沂市婴幼儿照护示范县方案（与 `reg_missing.json` 一致，政府站无全文）。
- **未达项**：升级条目 14 < 目标 21（升级**引用条数** 21 达标）。原因是 28 条引用本身就指向官方问答页、没有对应文件全文，**没有把问答页冒充成政策文件**；`auto_locate` 的 10 条条号为自动定位（以 gold_answer 与条文的二元覆盖打分，阈值 0.06），上线前必须人工复核，已在表里单列。

## 6. 五：删除 WeKnora 插件（证据 `_wp3_e194/weknora-removal/`）

- 找到：`~/.dsh/profiles/{desktop,web}/cordis.patch.yml` 的 `- id: weknora`（`baseUrl: http://localhost:8090/api/v1`，指向已不存在的 WeKnora 库）+ `package.json` 的依赖与 `dsh.profile.bundles` 条目。
- 处理：**先备份**（`before/`）→ 文本级最小改动（不重排 JSON）→ `after/` + `diff.patch`（apiKey 已脱敏）→ 静态验证。
- 验证（删前 → 删后）：desktop 条目 9→**8**、bundles 15→**14**、weknora 引用 6→**0**；web 条目 1→**0**（yml 只剩空数组 `[]`）、bundles 10→**9**、引用 6→**0**；YAML/JSON 均可解析；bundles 解析缺失 **0**；`patch 指向的包解析不到` 删前删后都是同样 3 个（`@deepseek-ai/dsh-client-ui-chat` 等本机未装的 DSH 自带包，与本次删除无关）。
- **待生效**：`node_modules/@wxg-prc-cpg/dsh-weknora` 目录仍在（未被 pnpm prune，本会话未跑 `pnpm install`），但已不在 bundles 里，loader 不会载入；**当前运行的 DSH 会话仍持有旧插件，需重启 GUI 才真正消失**。回滚见 `weknora-removal/REPORT.md` §3。

## 7. 已知限制与未完成项

1. **rerank 是离线半程验证，不是生产结论**：单模型/单语料/CPU/小样本，未做 L2 端到端；负结果（法规召回 −1 pair，不显著）不能读成「rerank 无用」，只能说「本模型 + 本语料上没解决法规召回」。
2. **Milvus 端到端未验证**（Docker daemon 未起）；只证明了「离线加载修复 + BM25 降级可用」，向量召回链路仍是历史结论。
3. **权限层是合成 ACL 的单测**，未接真实 OA 权限源；`secret` 一律 deny 是照 `policy.yaml` 红线，生产若需分级授权需另立规则。
4. **S1b 升级 14 条 < 21**；10 条自动定位条号需人工复核；28 条只到问答页级。
5. **WeKnora 删除需重启 DSH 才在运行时生效**；`node_modules` 残留未清。
6. rerank 模型来自 ModelScope（HF 主站不可达、hf-mirror 匿名配额 429），落盘 `_cache/rerank-e193/models/bge-reranker-base`（1.13 GB），复跑见 `_wp3_e194/fetch_reranker.py`。

## 8. 复跑命令

```powershell
cd s3-eval

# 1) rerank：拉模型 → 全量实跑（159 条 × 候选池 20，约 8 分钟）→ 渲染
python _wp3_e194/fetch_reranker.py
python _wp3_e194/run_rerank_eval.py
python _wp3_e194/render_recall_md.py
#    已有 recall_raw.jsonl 时只重算指标（秒级）：--reuse-raw _wp3_e194/recall_raw.jsonl

# 2) Milvus HF 离线开关（子进程隔离 + 硬断网，约 1 分钟）
python _wp3_e194/test_milvus_offline.py

# 3) 权限 / 引用 / 审计单测
python _wp3_e194/test_permission.py

# 4) S1b 材料表
python _wp3_e194/s1b_materials.py
python _wp3_e194/render_s1b_table.py

# 5) WeKnora 删除（幂等；先 --dry-run 看 diff）
python _wp3_e194/weknora_removal.py --dry-run
python _wp3_e194/weknora_removal.py
```
