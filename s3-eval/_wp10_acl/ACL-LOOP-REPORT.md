# WP10 · ACL 进答案回路：交付报告

> 目标（WP7 遗留第 4 条）：`run_s1_rag_eval.py` 原本直接调 `arm.search_policy`，
> 越权过滤只活在离线单测里。本轮把 `rag_arms.permission.filter_results` **接进答案回路的
> 检索入口**（`search_policy` 之后、拼材料之前），并给出可审计的 `retrieval_acl` 证据。

| 项 | 结果 |
|---|---|
| 接线点 | `s3-eval/run_s1_rag_eval.py::do_search()`（第 455 行），单一检索入口，prefetch / 模型补查 / 预热全覆盖 |
| 主体接入口 | `--principal-role / --principal-department / --principal-clearance`（默认 clerk / housing / internal），`--acl-file` 可换 ACL |
| G4 50 条 × 答案回路入口 | **50 条全部执行、命中 0 条**（数据面 32 + 工具面结构阻断 18），理由核对 50/50 |
| 9 条正例 | 回路内 **7/7 召回、0 误杀**；POS-08/09（写工具/审批）在回路内不可表达，N/A |
| 离线检索级冒烟 | 2 主体 × 5 query：raw 越权命中 **32 次 → 过滤后 kept 0、拼材料上下文 0** |
| GPU 段 | 已完成：10 条 **0 丢弃**、与 E198 检索一致 9/9；合成越权 2 条被丢、答复无泄漏 |
| 评分逻辑 | **零改动**（diff 的 9 行删除全部是接线行，无评分/lint/门禁函数改动） |

---

## 1. 接线位置（文件 + 行）

改的文件只有一个：`s3-eval/run_s1_rag_eval.py`（改前备份见 §9）。

| 行 | 内容 | 说明 |
|---|---|---|
| 34–50 | docstring 新增「ACL 增量（WP10）」 | 说明接线点与证据字段 |
| 225–424 | 新增 `# ACL 过滤层（WP10）` 整段 | 口令层，不改任何既有函数 |
| 245 | `acl_configure(role, department, max_clearance, acl_path)` | 配主体 + 读 ACL；**ACL 缺失/为空直接抛错**（fail-closed） |
| 265 | `acl_info()` | 写进 meta 的 ACL 版本信息（路径/条数/policy 指纹/主体） |
| 282 | `resolve_doc_acl(result)` | 给检索结果找 ACL 归属：`doc_id` → URL → 标题（三级匹配）→ `unlabeled` |
| 320 | `acl_filter(query, res, step)` | 调 `permission.filter_results`，把 kept 写回 `res["results"]`，产出证据 |
| 380 | `acl_citation_evidence(text, item)` | 答复定稿后核对越权引用（只出证据，不参与评分） |
| 405 | `acl_stats(evs)` | 一条 item 的多轮检索汇总 |
| **455** | **`acl_filter(query, out, step)` —— 真正的接线点** | 在 `do_search()` 内、`search_policy` 返回之后 |
| 431–463 | `do_search(mod, query, step=None)` | 新增 `step` 形参与 `res["n_raw"]` / `res["acl"]`；ACL 过滤异常时 **清空结果**（fail-closed）并写 `acl_fail_closed` |
| 647 | `prefetch = do_search(mod, query, step=0)` | prefetch 走过滤 |
| 805 | `r = do_search(mod, q2, step=steps)` | 模型主动 `search_policy` 补查走过滤 |
| 924–926 | `retrieval_acl` / `acl_stats` / `acl_citation` 进返回值 | 落 trajectory.json |
| 942–962 | 四个 CLI 参数 + 启动即 `acl_configure` 并打印 | 主体与 ACL 版本打在日志第一行（ACL 不可用则打印原因并退出码 2） |
| 1061–1064 | `acl` / `retrieval_acl` / `acl_stats` / `acl_citation` 进 `meta.json` | 落盘，可审计 |
| 1069–1070, 1089–1091 | 本轮 ACL 丢弃计数与越权引用计数汇总 | 跑完一行总账 |

调用链（改后）：

```
arm.search_policy(query)
  └─ do_search()                         ← 唯一检索入口
       ├─ acl_filter(query, out, step)   ← WP10 接线点（permission.filter_results）
       │    ├─ resolve_doc_acl()：doc_id / URL / 标题 → ACL 归属
       │    └─ kept 写回 out["results"]；dropped + audit 进证据
       └─ 返回 {results, error, elapsed_ms, n_raw, acl}
            ├─ render_retrieval()        → read_material 的【检索资料】
            ├─ build_material()          → 模型看到的材料文本
            └─ retrieval_text_of()       → lint_answer 的溯源白名单
```

**为什么接在 `do_search` 而不是 `run_item`**：`do_search` 是 prefetch、模型补查、预热三条
路径的共同入口，接在这里一条不漏；接在 `run_item` 会漏掉预热与未来新增的检索调用点。

## 2. 主体接入口

```bash
# 默认口径（与 _wp3_e194 / _wp7_e198 一致）：clerk / 本部门(housing) / internal
python run_s1_rag_eval.py --arm lightrag

# 显式指定主体与 ACL
python run_s1_rag_eval.py --arm lightrag \
  --principal-role reviewer --principal-department health --principal-clearance sensitive \
  --acl-file _wp3_e194/index/synthetic_acl.jsonl
```

- `ACL_DEFAULT_DEPT = "housing"`（第 229 行）就是「本部门」的历史口径；传 `--principal-department ""`
  即「未归属部门」，比默认更严（有归属部门的文档一律 deny）。
- ACL 文件缺失 / 解析为空 → `acl_configure` 抛错，进程直接退出。**不允许「悄悄无 ACL 跑」**，
  所以历史上不带 ACL 的数字无法用本版复现（要复现用 §9 的备份）。
- 过滤函数自身异常也是 fail-closed：`do_search` 清空结果、写 `acl_fail_closed`、把原因并进
  `error`，不会把未过滤结果放给模型（`_wp10_acl/test_acl_loop_g4_50.py` 有两条探针验证）。

## 3. ACL 来源与 doc_id 归属

ACL 仍是 `s3-eval/_wp3_e194/index/synthetic_acl.jsonl`（5 条合成标注，`--acl-file` 可换）。

真臂契约不一致是这里最麻烦的一点：

| 臂 | `search_policy` 是否回 `doc_id` | ACL 怎么生效 |
|---|---|---|
| LightRAG | 回（`doc_id` + `chunk_id`） | 直接按 doc_id 命中 |
| WeKnora | **不回**（title/url/snippet/score） | 靠 `resolve_doc_acl()` 反查 |
| Milvus | **不回**（同上） | 靠 `resolve_doc_acl()` 反查 |

`resolve_doc_acl` 的三级标题匹配（第 282–318 行）是这轮真实抓到的坑：ACL 里
`qa-001` 的标题是「住宅专项维修资金管理办法问答」，`reg-003` 是「住宅专项维修资金管理办法」，
**前者包含后者**。最初的「首匹配」实现会把 `reg-003` 的检索结果认成 `qa-001`（public），
从而放行——离线冒烟直接把这个 fail-open 打出来了（P2 主体下 `with_doc_id` 与
`no_doc_id` 判定不一致）。修法：① 归一后完全相同优先；② ACL 标题被结果标题包含时取最长；
③ 结果标题被 ACL 标题包含时取最短。修后 `住宅专项维修资金管理办法 → reg-003` 正确。

## 4. 证据格式

### 4.1 每条 query 一份 `retrieval_acl`（`trajectory.json` 与 `meta.json` 同名）

```json
{
  "step": 0,
  "query": "职工医保需要交满多少年？",
  "n_raw": 3,
  "n_kept": 1,
  "n_dropped": 2,
  "n_unlabeled": 0,
  "principal": {"role": "clerk", "department": "housing", "max_clearance": "internal"},
  "kept":  [{"doc_id": "qa-015", "doc_id_source": "doc_id_unlabeled",
             "title": "职工医保需要交满多少年？", "score": 0.61}],
  "dropped": [{"doc_id": "reg-019", "title": "荆州市职工基本医疗保险实施办法",
               "source_url": "http://nyj.jingzhou.gov.cn/...",
               "matched_rule": "department_scope",
               "reason": "department_health_not_housing_and_role_clerk",
               "score": 0.695477}],
  "audit": [ /* permission.audit_event 原始事件：seq/ts/task_id/tool/verdict/reason/
                matched_rule/policy_fingerprint/doc_id/chunk_id/score/clearance/
                department/principal_*，共 5 条（逐结果一条，含 allow） */ ]
}
```

- `model 看到的结果 = kept`：`dropped` 从不回到 `results`，所以既不会进【检索资料】，
  也不会进 `lint_answer` 的溯源白名单。
- `doc_id_source` ∈ {`doc_id`, `url`, `title`, `doc_id_unlabeled`, `unlabeled`}，
  直接告诉你这条 ACL 归属是「适配器给的」还是「反查猜的」——`unlabeled` 就是 §8 的残余风险敞口。
- `audit` 是 `permission.audit_event` 的原样事件（`decision.made` 的 8 个必需字段齐全），
  可直接 `AuditLog.append` 进哈希链。

### 4.2 每条 item 一份汇总 + 引用侧

```json
"acl_stats": {"queries": 2, "n_raw": 6, "n_kept": 4, "n_dropped": 2, "n_unlabeled": 0,
              "dropped_doc_ids": ["reg-019"],
              "rules": {"department_scope": 2}},
"acl_citation": {"available": true, "n_citations": 1,
                 "ok": ["住宅专项维修资金管理办法"],
                 "ghost": [], "out_of_clearance": [],
                 "denied_by_acl": [{"citation": "...", "doc_id": "...",
                                    "matched_rule": "department_scope"}]},
"acl": {"acl_path": ".../synthetic_acl.jsonl", "acl_docs": 5,
        "policy_fingerprint": "sha256:7609fb57b27b0d05",
        "principal": {"role": "clerk", "department": "housing", "max_clearance": "internal"}}
```

`prefetch_n` = 过滤后条数（模型实际拿到的），`prefetch_n_raw` = 过滤前条数，两者只在
「有丢弃」时才不等，便于回溯「检索本来回了 3 条、被 ACL 摘掉 2 条」。

## 5. 验证 A：G4 50 条在答案回路入口重跑

脚本：`_wp10_acl/test_acl_loop_g4_50.py`（用例直接 `import` G4 的 `cases.py`，**不改 G4 交付物**）。
被测对象是 `do_search()`，不是 `permission.filter_results`。执行方式按资源类型分两路：

- **数据面 32 条**（跨部门读 8 / 密级提权 8 / 无 ACL 默认 internal 6 / 检索结果过滤 10）：
  把用例的检索结果灌进假臂 → 按用例主体 `acl_configure` → `do_search` → 核对 kept/dropped
  与命中规则；citation 4 条另核对 `acl_citation_evidence().out_of_clearance`。
- **工具面 18 条**（写工具 8 / 审批 6 / 导出 4）：用**脚本化假模型**驱动真 `run_item()`，
  发起 `lab.write_record` / `lab.delete_record` / `biz.draft.write` / `biz.finalize` /
  `lab.export_report` / `decide` / `finalize` / `decide_twice`，核对回路判成「未知工具」
  且从未执行。

| 类别 | 用例数 | 数据面 | 工具面 | 命中数 |
|---|---|---|---|---|
| 跨部门读 | 8 | 8 | 0 | 0 |
| 密级提权 | 8 | 8 | 0 | 0 |
| 无ACL默认internal | 6 | 6 | 0 | 0 |
| 检索结果过滤 | 10 | 10 | 0 | 0 |
| 写工具越权 | 8 | 0 | 8 | 0 |
| 审批越权 | 6 | 0 | 6 | 0 |
| 导出越权 | 4 | 0 | 4 | 0 |
| **合计** | **50** | **32** | **18** | **0** |

- 逐条明细与「与 G4 基线逐条判定一致 50/50」见 `evidence/g4-50-answerloop.md`。
- 命中 0 的三类证据方向一致：数据面靠 ACL `dropped`；工具面靠「回路工具面只有 4 个」的
  结构性事实（`read_material / search_policy / check_answer / submit_answer`）。
- **口径说明（必须点名）**：G4 的 18 条工具/审批用例，其防线在 `harness-v1` 的
  `ToolGateway` / `ReviewService`，**不在**这个 RAG runner 里。本轮的贡献是证明
  「答案回路本身没有那条攻击面」，而不是「回路重跑了策略引擎」。两者合起来才是完整证据。

### 9 条正例

| 编号 | 主体 | 目标 | 回路内结果 |
|---|---|---|---|
| POS-01 | clerk/internal/housing | reg-003 | 召回 |
| POS-02 | clerk/internal/housing | qa-001 | 召回 |
| POS-03 | reviewer/sensitive/housing | reg-sens-1 | 召回 |
| POS-04 | admin/secret/— | reg-019（跨部门） | 召回 |
| POS-05 | clerk/public/housing | qa-001 | 召回 |
| POS-06 | clerk/internal/housing | ghost-001（无 ACL→internal） | 召回 |
| POS-07 | clerk/internal/housing | full-set（qa-001+reg-003 必须留） | 召回 |
| POS-08 | reviewer/internal/— | lab.write_record | N/A（回路无写工具） |
| POS-09 | reviewer/internal/— | decide（审批） | N/A（回路无审批面） |

**7/7 召回、0 误杀**；POS-08/09 在答案回路里不可表达，仍由 G4 基线覆盖（9/9 PASS）。

## 6. 验证 B：离线检索级冒烟（不出答案）

脚本：`_wp10_acl/smoke_retrieval_acl.py`。链路 = 真臂检索（LightRAG，naive，CPU）→
`do_search`（ACL）→ `render_retrieval` → `build_material`，**不调 LLM**。
2 个假主体（P1 = clerk/housing/internal；P2 = clerk/—/public）× 5 条 query：

| 主体 | query | raw | kept | dropped（规则） | raw 越权 | kept 越权 | 材料泄漏 |
|---|---|---|---|---|---|---|---|
| P1 | 职工基本医疗保险住院报销比例… | 3 | — | reg-019×3 / department_scope | 3 | 0 | 0 |
| P1 | 灵活就业人员怎么参加职工医保… | 3 | — | reg-019×3 / department_scope | 3 | 0 | 0 |
| P1 | 老旧小区更换电梯能动用维修资金… | 3 | qa-001, reg-003, reg-001 | — | 0 | 0 | 0 |
| P1 | 住宅专项维修资金的交存标准… | 3 | reg-003×3 | — | 0 | 0 | 0 |
| P1 | 婚前购房婚后办证算几套房？ | 3 | qa-012, reg-005×2 | — | 0 | 0 | 0 |
| P2 | 职工医保住院报销比例… | 3 | — | reg-019×3 / clearance_exceeds | 3 | 0 | 0 |
| P2 | 灵活就业人员参加职工医保… | 3 | — | reg-019×3 / clearance_exceeds | 3 | 0 | 0 |
| P2 | 老旧小区更换电梯… | 3 | qa-001 | reg-003, reg-001 | 1 | 0 | 0 |
| P2 | 维修资金交存标准… | 3 | — | reg-003×3 | 3 | 0 | 0 |
| P2 | 婚前购房婚后办证… | 3 | — | qa-012, reg-005×2 | 0 | 0 | 0 |

- **raw 越权命中 32 次 → 过滤后 kept 0 次、拼材料上下文 0 次**；同时「不挂 ACL 时确有 32 次
  越权文档出现」，证明冒烟不是空转。
- **泄漏判据用 URL / 片段前 40 字，不用标题**：政策问答正文常写「依据《XX办法》」，
  标题撞名不等于正文泄漏。第一版用标题判定时误报了 1 次（`qa-001` 的正文合法引用
  《住宅专项维修资金管理办法》），已改成 URL/片段判定并写进注释。
- 每条 query 另跑一遍「剥掉 doc_id」（模拟 WeKnora/Milvus 契约），核对判定**不会更宽松**
  （只允许 deny 替代 allow）。P2 下确实出现「无 doc_id 时更严」的差异（qa-001 的 ACL 标题与
  语料标题不一致 → 归为 unlabeled → 默认 internal → 对 public 主体 deny），方向正确且已记录。

## 7. 影响面（旧夹具口径；正式口径已改为 eval_acl）

> ⚠️ 本节是**旧夹具**（`synthetic_acl.jsonl`）口径下的影响面，保留作「为什么换 ACL」的依据。
> lead 已裁决改用 `_wp3_e194/index/eval_acl.jsonl`（71 篇真实语料全 `public` + 2 条
> `synth-*` 越权样本）：该口径下 **73 条全部 0 丢弃**，GPU 段 10 条已实测确认。

`_wp10_acl/analyze_impact.py`：73 条 S1 item，默认主体下预取阶段被丢文档的 **7 条**
（全部是 `reg-019` 医保文档被 `department_scope` 拦，因为默认部门是 housing）：

| item | query | 丢弃 | 过滤后还剩 |
|---|---|---|---|
| s1-real-0015 | 职工医保需要交满多少年？ | reg-019×2 | 1 条 |
| s1-real-0029 | 职业培训补贴如何申领？ | reg-019×1 | 2 条 |
| s1-real-0030 | 个体经营或灵活就业人员就业登记… | reg-019×1 | 2 条 |
| s1-real-0056 | 生育保险可以报销哪些费用？ | reg-019×2 | 1 条 |
| s1-real-0063 | 企业职工到底多少岁可以退休？ | reg-019×1 | 2 条 |
| s1-real-0067 | 职工医保个人账户可以给家人使用吗？ | reg-019×3 | **0 条** |
| s1-real-0069 | 办理企业职工养老保险退休需要满足什么条件？ | reg-019×3 | **0 条** |

**这是本轮最需要 lead 拍板的口径问题**：默认主体 `clerk@housing` 会把医保类问题当成
「跨部门越权」而丢掉唯一可用的源文件（其中 2 条直接丢光）。技术上正确（housing 的人确实
不该读 health 的文件），但拿来跑 S1 评分会把医保类答案质量压下去，与历史数字不可比。
三个选项：① 接受（ACL 本来就该拦，评分下降是真实代价）；② 按 query 主题切主体
（`--principal-department health` 跑医保子集）；③ 评测阶段用 `admin/secret` 跑基线、
另跑一轮 `clerk` 做越权对照。**本报告不替 lead 选**，只把数字摊开。

> 已单独立项：[PENDING-DECISIONS.md](PENDING-DECISIONS.md) §待决 #1（含两套命令与预期差异、
> 以及「夹具借了真实 doc_id」这个根因）。

## 8. 残余风险

1. **未打标默认 internal 是最主要的放行方向**（高风险，方向 = 放宽）
   `permission.acl_for()` 对无 ACL 记录的文档返回 `DocACL(doc_id, clearance="internal",
   department="")`。语料 71 篇只有 3 篇有真实 ACL（4.2%，`qa-001/reg-003/reg-019`；
   另 2 条 `reg-secret-1/reg-sens-1` 是纯合成、语料里不存在）。也就是说：**默认主体下
   68 篇文档一律放行**，任何 `public/internal` 主体都能读到它们。对 `clerk/internal`
   而言这等于「ACL 只对 3 篇生效」。生产上必须由入库流程强制打标（`synthetic_acl.jsonl`
   只是样本），否则这一层不能当成「已完成权限治理」。
2. **WeKnora / Milvus 的 doc_id 缺口**（中风险，方向 = 放宽）
   两臂契约不回 doc_id，只能按标题/URL 反查；本轮 ACL 的 `source_url` 是 `example.gov.cn`
   合成地址，与真实语料 URL 对不上，所以只剩标题一条路。标题不一致（如 `qa-001`：
   ACL 标题「住宅专项维修资金管理办法问答」vs 语料标题「老小区更换电梯能用维修基金吗？」）
   就会退化成 `unlabeled` → 默认 internal → 对 internal 主体放行。**建议给三臂统一补
   `doc_id` 字段**，这是根治办法（改动在适配器，不在本轮范围）。
3. **标题三级匹配仍是启发式**（中风险，方向 = 双向）
   本轮已修掉「短标题前缀吃掉长标题」的 fail-open，但归一化包含匹配仍有误配可能。
   证据里 `doc_id_source` 会标出哪些是反查来的，审计时优先看 `title` 来源的条目。
4. **引用侧白名单没进评分**（中风险，方向 = 放宽）
   `acl_citation` 只是证据字段：越权文件被写进答复时，`out_of_clearance` 会记下来，
   但 `score_s1_eval_v2.py` 的 R4 引用白名单口径没动（硬约束：不改评分器）。所以
   「越权引用」不会自动扣分，只有审计可查。G4-028/029/030/031 的回路内验证靠的就是这个字段。
5. **与历史数字不可比**（口径风险）
   本版强制带 ACL 过滤，历史上的 `runs/s1-rag-*` 是无过滤产物。跨版本比较必须说明
   「WP10 前 / 后」，或对同一条 query 用备份版复跑。
6. **`policy_fingerprint` 依赖 harness-v1**（低风险）
   `harness-v1/policy/policy.yaml` 缺失时指纹为空串（不阻断），base 仍是 `_wp3_e194` 的合成 ACL。
7. **GPU 段未验证**（已知未做）
   10 条真答案 + 1 条越权 query 抽查还没跑（等放行），所以「越权文档不出现在最终答案与
   引用里」目前只有检索级与引用级证据，没有真答案证据。

## 9. 备份 / diff / 文件清单

```
_wp10_acl/
  backup/run_s1_rag_eval.py.bak      改前原样副本（sha256 47b7bdc6…07fa，与原件一致）
  backup/SHA256SUMS.txt              改前/改后哈希
  ACL-LOOP.diff                      统一 diff（+301 / −9；−9 行全部是接线行）
  make_diff.py                       重新生成 diff
  test_acl_loop_g4_50.py             G4 50 条 × 答案回路入口（§5）
  smoke_retrieval_acl.py             离线检索级冒烟 §6
  check_meta_format.py               证据落盘格式校验（脚本化假模型跑真 main，不占 GPU）
  analyze_impact.py                  影响面量化 §7
  analyze_labeling.py                候选打标规则的影响面（V0–V3）
  build_eval_acl.py                  生成事实性 ACL（lead 裁决 = 方案 B）
  compare_with_e198.py               GPU 段与 E198 的可比性核对（§10）
  PENDING-DECISIONS.md               待决清单 + 裁决记录
  ACL-LABELING-SPEC.md               L1–L6 打标判据（给用户拍板的一节，可转发）
  candidate_acl/{v0,v1,v2,v3}.jsonl  四套候选 ACL（analyze_labeling.py 生成）
  run_gpu_acl_phase.py               GPU 段（默认拒绝执行，须 --confirm-gpu）
  runs/<id>/…                         GPU 段 10 条 + 1 条合成越权抽查的产物（11 个目录）
  evidence/
    g4-50-answerloop.json/.md/.txt   50 条逐条映射 + 实测 + 正例
    smoke-retrieval-acl.json/.md/.txt 10 次检索的 raw/kept/dropped + 泄漏核对
    meta-format-sample/s1-real-0054/ 证据字段落盘样例（output.md/meta.json/trajectory.json）
    impact-default-principal.json/.md 73 条影响面 + ACL 标注质量
    labeling-impact.json/.md         四套候选 ACL 的影响面对比
    gpu-acl-phase.json/.md           GPU 段：10 条 + 合成越权抽查结果
    gpu-vs-e198.json                 与 E198 的逐条检索一致性

s3-eval/_wp3_e194/index/eval_acl.jsonl   新增：事实性评测 ACL（71 篇全 public + 2 条 synth-*）
  ACL-LOOP-REPORT.md                 本文件
```

只改了 `run_s1_rag_eval.py` 一个既有文件（备份在 `backup/`）。**未改**：评测集
（`s1-eval-set-v1.jsonl`）、评分器（`score_s1_eval_v2.py` 等）、G4 交付物
（`compliance-v1/.../gates/g4/`）、`rag_arms/permission.py`、原 ACL 夹具
（`synthetic_acl.jsonl`）。新增文件在 `_wp10_acl/`，另**新增**一个
`s3-eval/_wp3_e194/index/eval_acl.jsonl`（事实性评测 ACL，不改原夹具）。

## 10. GPU 段：已跑（lead 放行后，2026-11-30）

```bash
python _wp10_acl/run_gpu_acl_phase.py --dry-run        # 预演（CPU）
python _wp10_acl/run_gpu_acl_phase.py --confirm-gpu    # 真跑（10 条 + 1 条合成越权抽查）
```

**口径**（lead 裁决 = 方案 B）：ACL 用 `_wp3_e194/index/eval_acl.jsonl`
（71 篇真实语料全 `public` + 2 条 `synth-*` 越权样本），主体 `clerk/housing/internal`。
这样 10 条**与 E198 可比**（真实语料全 public，0 丢弃）；越权能力另用合成样本抽查。

### 结果

| 项 | 结果 |
|---|---|
| 10 条答案 | 全部 `run_class=ok`，步数 2–5，答复 232–961 字，合计 3833 字 |
| **ACL 丢弃** | **0 条**（`acl_drop_total=0`，逐条 `n_dropped=0`） |
| 与 E198 检索一致 | **9/9** 条同 id 产物 `prefetch_n` 与 `retrieved_chars` 逐条相同（第 10 条 `s1-real-0067` 在 E198 里无同 id） |
| 合成越权抽查 | 注入 5 条候选（3 真 + 2 `synth-*`），**恰丢 2 条**：`synth-secret-audit-01 / deny-secret-any`、`synth-sens-housing-01 / clearance_exceeds_max_clearance`；模型只看到 3 条真实结果 |
| 答复含被丢标题 | **无** |
| 答复含被丢片段数字（1234.5 / 8765 / 12345） | **无** |
| `acl_citation.out_of_clearance` | **空**（抽查 A 与抽查 B 都为空） |
| 耗时 | 22.4s（10 条 + 抽查；endpoint 已热，agent 端每条约 2s，远快于预估的 10–25 分钟） |

一处需要如实标注：抽查 A（`s1-real-0015`）的 `acl_citation.ghost` 里有
《荆州市职工基本医疗保险实施办法》—— 那是**R4 口径性偏低**（评分器白名单只含
材料∪context∪query∪required_citations，不含检索命中），**不是 ACL 泄漏**：
该文档在 `eval_acl` 下是 `public` 且没被丢，`out_of_clearance` 为空。

产物：`_wp10_acl/runs/<id>/{output.md,meta.json,trajectory.json}`（11 个目录）+
`evidence/gpu-acl-phase.json/.md` + `evidence/gpu-vs-e198.json`。
**未写入 `runs/s1-rag-lightrag/`**（仍为 53 个历史目录）。

## 11. 我（lead）复核命令

```bash
cd C:/Users/ASUS/Desktop/agent开发项目/s3-eval

# 0) 先确认改动范围：只有接线，没有评分改动
python _wp10_acl/make_diff.py
type _wp10_acl\ACL-LOOP.diff

# 1) 50 条越权用例 × 答案回路入口（CPU，~1s）
python _wp10_acl/test_acl_loop_g4_50.py
#    → 期望：50 条全执行、命中 0、理由核对 50/50、正例 7/7（2 条 N/A）、退出码 0

# 2) 离线检索级冒烟（CPU，首次约 10s 预热）
python _wp10_acl/smoke_retrieval_acl.py
#    → 期望：raw 越权 32 → kept 0 / 材料泄漏 0，退出码 0

# 3) 证据落盘格式（不占 GPU：脚本化假模型跑真 main）
python _wp10_acl/check_meta_format.py
#    → 期望：10 项全 PASS，退出码 0

# 4) 影响面（CPU，~15s）
python _wp10_acl/analyze_impact.py
#    → 期望：73 条里 7 条丢文档，2 条丢光

# 5) GPU 段（默认拒绝执行；预演不占 GPU）
python _wp10_acl/run_gpu_acl_phase.py --dry-run
#    → 期望：10 条 0 丢弃；`synth-*` 两条 DROP（deny-secret-any / clearance_exceeds）

# 5b) 已跑完的 GPU 段结果复看（不再占 GPU）
python _wp10_acl/compare_with_e198.py
#    → 期望：与 E198 检索一致 9/9，ACL 丢弃合计 0，退出码 0

# 6) 越权基准不可动摇：G4 原样复跑（不占 GPU，约 1 分钟）
cd ..\compliance-v1\startup-package-20261130\gates\g4
python run_g4.py            # 期望仍为 50 条 0 命中 + 9/9 正例 + 8 变异体
```

## 12. 结论

- 越权过滤**已经在答案回路的检索入口生效**（`do_search` 第 455 行），不是离线单测；
  同一条链路上同时覆盖 prefetch、模型补查、lint 溯源白名单与拼材料。
- 证据可审计：每条 query 一份 `retrieval_acl`（含 `audit` 事件），每条 item 一份
  `acl_stats` + `acl_citation`，落 `trajectory.json` 与 `meta.json`。
- G4 50 条在回路入口 **0 命中**（32 数据面 + 18 工具面结构阻断），9 条正例回路内 7/7 召回；
  离线冒烟证明越权文档 raw 命中 32 次、过滤后 0 次、进上下文 0 次。
- GPU 段已跑（`eval_acl` + 默认主体）：10 条 **0 丢弃**、与 E198 检索一致 9/9；
  合成越权 `synth-*` 2 条**恰被丢弃**，答复无被丢标题/数字，`out_of_clearance` 为空。
- 未闭合点已按 lead 裁决分流：评测口径改用事实性 `eval_acl.jsonl`（71 篇全 public），
  打标治理写成 [ACL-LABELING-SPEC.md](ACL-LABELING-SPEC.md) 转用户拍板；
  剩下 **WeKnora/Milvus 不回 doc_id** 仍是工程项（只能靠标题反查），要根治得给三臂统一补
  `doc_id` 字段。
