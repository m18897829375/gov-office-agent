# WP10 待决清单 + 建议

> 状态：**两项已由 lead 裁决，落地情况见下表**；对用户的打标口径问题已单独立成
> [ACL-LABELING-SPEC.md](ACL-LABELING-SPEC.md)（可直接转发）。

## 裁决记录（lead 2026-11-30）

| 待决 | 裁决 | 落地 |
|---|---|---|
| #1 默认主体丢文档 | 方案 **B**：事实性 ACL（71 篇全 public）+ 越权回归改用合成样本；另同意加 `--out-root` 分目录 | `_wp3_e194/index/eval_acl.jsonl`（73 条）；`run_s1_rag_eval.py` 新增 `--out-root`（+2 行）；A-1/A-2 命令保留为可选对照 |
| #2 68/71 无标注 | 口径 = 候选 V2：公开页 public + 部门留空 + `synth-*` 越权样本 | 同上；`candidate_acl/v2.jsonl` 升格（合成样本已改 `synth-*`，不占真实 doc_id） |
| GPU 段 | 放行，用 `eval_acl.jsonl` + 默认主体跑 10 条，另加 1 条合成越权抽查 | 已跑完：10 条 **0 丢弃**、与 E198 检索一致 **9/9**；`synth-*` 2 条恰被丢（`deny-secret-any` / `clearance_exceeds`），答复无被丢标题/数字，`out_of_clearance` 空（`evidence/gpu-acl-phase.md`） |

> 原始分析与命令见下文（保留作依据）。A-1/A-2 若要跑，用 `--out-root` 分目录：
> `runs/s1-rag-lightrag-acl-admin/` 与 `runs/s1-rag-lightrag-acl-clerk/`。

---

## 待决 #1：默认主体会丢文档（7/73，其中 2 条丢光）

### 事实

现状 ACL（`_wp3_e194/index/synthetic_acl.jsonl`，5 条合成标注）在默认主体
`clerk / housing / internal` 下，73 条 S1 query 的**预取阶段**：

- **7 条** query 有文档被丢弃（合计 13 条结果），全部是 `reg-019` 被 `department_scope` 拦；
- 其中 **2 条丢光**（`s1-real-0067` 职工医保个人账户、`s1-real-0069` 企业职工养老保险退休条件）：
  一条检索资料都不剩，回答只能靠材料/常识 → 这两条的答案质量与历史不可比；
- 5 条从 3 条结果降到 1–2 条。

**根因不是 ACL 逻辑，是夹具标注与事实冲突**：`reg-019` 在语料里是
「荆州市职工基本医疗保险实施办法」（`nyj.jingzhou.gov.cn` 已公开发布的法规），
合成夹具却把它标成 `internal/health`。也就是说，这 7 条的丢弃来自「拿测试夹具当生产标注」。

### 三个方案

| 方案 | 做法 | clerk/housing 影响 | 与 E198 可比 | 越权演示能力 |
|---|---|---|---|---|
| **A（你倾向）** | 基线用 `admin / — / secret`，另跑 clerk 越权对照子集 | 基线 0 丢弃；对照子集 7 条受影响 | ✅ 完全可比 | ✅ 对照子集里可演示 |
| **B（我建议补一条）** | 新增事实性 `eval_acl.jsonl`（71 篇全 public、部门空）+ 保留 2 条纯合成越权样本 | 0 丢弃 | ✅ 完全可比 | ✅ 仍可演示（合成样本） |
| C | 全部 71 篇打 public + 按主题挂部门 | **57/73 受影响、17 条丢光** | ❌ | ✅ |

方案 C 的数据（`evidence/labeling-impact.md` V1）说明：**给公开页面挂部门等于让
clerk@housing 只能回答住房类问题**，与「门户政策问答」这个产品定位直接冲突。不建议。

### 方案 A 的两套命令（**已备好，未跑**）

```bash
cd C:/Users/ASUS/Desktop/agent开发项目/s3-eval

# A-1 评测基线（与 E198 可比）：admin 跨部门 + secret 上限（secret 文档仍被红线拦）
#     预期：73 条全部 0 丢弃；meta.acl_stats.n_dropped = 0；与 E198 的 prefetch_n 一致
python run_s1_rag_eval.py --arm lightrag \
  --principal-role admin --principal-department "" --principal-clearance secret \
  --acl-file _wp3_e194/index/synthetic_acl.jsonl

# A-2 越权对照子集（只跑被影响那 7 条，不覆盖 A-1 产物：产物目录同名前先改名/分臂目录）
#     预期：7 条里 5 条剩 1–2 条结果、2 条（0067/0069）0 条；acl_drop=13
python run_s1_rag_eval.py --arm lightrag \
  --principal-role clerk --principal-department housing --principal-clearance internal \
  --ids s1-real-0015,s1-real-0029,s1-real-0030,s1-real-0056,s1-real-0063,s1-real-0067,s1-real-0069 \
  --acl-file _wp3_e194/index/synthetic_acl.jsonl
```

⚠️ **两套都会写 `runs/s1-rag-lightrag/<id>/`**，会与既有 E198 产物撞目录。建议二选一：
① 用备份版 runner（`_wp10_acl/backup/run_s1_rag_eval.py.bak`）跑 A-1 保持历史可比；
② 我给 runner 加一个 `--out-root` 参数（+3 行，不碰评分），把 A-1/A-2 分到
`runs/s1-rag-lightrag-acl-admin/` 与 `runs/s1-rag-lightrag-acl-clerk/`。
**这条要你点头我才动**（因为要再改一次 runner）。

### 方案 B 为什么建议补

`eval_acl.jsonl` = 71 篇 `public + department=""` + 2 条纯合成越权样本（`reg-sens-1`/`reg-secret-1`）。
好处：① 事实正确（这些本来就是公开发布物）；② clerk 基线 0 丢弃，**不需要换 admin 就能与 E198 比**；
③ 越权回归（G4 / 冒烟 / GPU 抽查）继续用合成样本，不污染真实文档的密级。
代价：多一个 ACL 文件 + 文档里要写清「夹具 ≠ 生产标注」。

### 裁决结果（已定：走 A+B）

1. **走 B（事实性 ACL）+ A 的对照保留**：`eval_acl.jsonl` 为正式评测口径；A-1（admin 基线）/
   A-2（clerk 越权对照 7 条）作为可选对照，用 `--out-root` 分目录跑，不覆盖 E198。
2. **`--out-root` 已加**（+2 行，不碰评分/断言），见 `ACL-LOOP.diff`。
3. 越权对照子集仍用 7 条；合成越权抽查改用 `synth-*` 样本（GPU 段已跑，见
   `evidence/gpu-acl-phase.md`）。

---

## 待决 #2：68/71 篇无 ACL 标注（数据治理，转用户）

### 事实（可直接转给用户）

- 语料 71 篇**全部是已公开发布的政府网页**：`qa_page` 45 篇（政策问答库）、
  `regulation` 26 篇（法规全文），站点集中于荆州市政府 E 线问答、兰陵县/蒙阴县/商河县
  政策问答、中国政府网、人大网、住建部、税务总局等。
- 现行 ACL 只覆盖 **3 篇**（4.2%）：`qa-001`（public）、`reg-003`（internal/housing）、
  `reg-019`（internal/health）；另外 2 条（`reg-secret-1`/`reg-sens-1`）是纯合成样本，
  语料里根本不存在。
- 因此现状下 **68 篇一律按「未打标 → 默认 internal」放行**：对 `clerk/internal` 而言，
  ACL 实际只对 3 篇起作用。这一层目前**不能算权限治理完成**，只能算「回路已接线」。

### 候选打标规则（按站点 / 按类型 / 按密级 / 按部门）

| 编号 | 维度 | 候选规则 | 落库字段 | 备注 |
|---|---|---|---|---|
| L1 | 站点 | 政府门户/部委官网的**已发布页面**一律 `public`（白名单域名，如 `*.gov.cn` 且页面可公开访问） | `clearance=public` | 71/71 命中；这条能一次覆盖 96% 语料 |
| L2 | 类型 | `doc_type=qa_page/regulation` → `public`；`draft/notice_internal/attachment_internal` → `internal` 起 | `clearance` | 与 L1 互校；类型是入库必填 |
| L3 | 密级 | `public` 已发布；`internal` 拟稿/过程稿/内部通知；`sensitive` 含未公开数据或个人敏感信息；`secret` 涉密（一律线下） | `clearance` | 与 `harness-v1/policy.yaml` 的 `Clearance` 枚举一致 |
| L4 | 部门 | **只对非 public 文档挂部门**；public 文档 `department=""` | `department` | 关键：public 挂部门 = 跨域检索被 `department_scope` 杀掉（方案 C 实测 57/73 受影响） |
| L5 | 缺省 | 入库未打标 → 拒绝入库（强制必填），而不是留空走默认 `internal` | — | 留空默认 internal 对公开语料是「过度收紧」，对内部语料是「恰好」；两者不能用同一个缺省 |
| L6 | 夹具隔离 | 合成越权样本（`reg-secret-1`/`reg-sens-1`）不得占用真实 `doc_id` | `doc_id` 命名空间 | 现行夹具借了 `qa-001/reg-003/reg-019` 三个真实 id，是待决 #1 的根因 |

### 影响面（CPU 实测，同一批 73 条原始检索结果）

| 变体 | ACL 条数 | clerk/housing/internal | admin/-/secret |
|---|---|---|---|
| V0 现状（5 条合成，3 条覆盖真实 id） | 5 | **7 条受影响，2 条丢光**，丢弃 13 | 0 |
| V1 全量 public + 按主题挂部门 | 71 | **57 条受影响，17 条丢光**，丢弃 113 | 0（admin 跨部门） |
| V2 全量 public + 部门留空 + 2 条合成越权样本（推荐） | 73 | **0** | 0 |
| V3 只修夹具（不再覆盖真实 id） | 2 | 0 | 0 |

候选 ACL 文件已生成在 `_wp10_acl/candidate_acl/{v0,v1,v2,v3}.jsonl`，可直接 diff 比较。

### 需要用户定的三个问题

1. **公开页面要不要挂部门？**（建议：不挂。挂了的代价是 57/73 条 query 被跨部门规则拦掉。）
2. **未打标文档的缺省值**：继续 `internal`（fail-closed，但公开语料会被过度收紧），
   还是入库时强制必填、缺省即拒绝入库？（建议后者。）
3. **谁来打标、多久复核一次？**（建议：入库流程按 L1/L2 自动打 `public`，
   L3 的 internal/sensitive/secret 由发文部门人工定；每季度抽检，抽检样本进回归。）

> 这三个问题已整理成**可转发给用户的一节**：[ACL-LABELING-SPEC.md](ACL-LABELING-SPEC.md)
> （含 L1–L6 判据表、四套口径的影响面、以及已落地的两个 ACL 文件的分工）。

### 我这边能立刻做的（不需额外授权）

- 生成 `_wp3_e194/index/eval_acl.jsonl`（V2 或 V3 变体）+ 一份 `ACL-LABELING-SPEC.md`
  （把上面 L1–L6 写成可执行的判据与示例）。
- runner 已支持 `--acl-file`，切换零改动。**要不要生成，等你回话**（避免造出没人认领的"生产标注"）。

---

## 附：本轮已交付、与被裁决项无关的部分

| 项 | 状态 |
|---|---|
| `do_search()` 接线（`s3-eval/run_s1_rag_eval.py:455`） | 完成，+297/−8，无评分改动 |
| G4 50 条 × 回路入口 | 50/0 命中，理由 50/50，正例 7/7（2 N/A） |
| 离线检索级冒烟 | raw 越权 32 → kept 0 / 材料上下文 0 |
| 证据落盘 | `retrieval_acl` / `acl_stats` / `acl_citation` 全 PASS |
| GPU 段（10 条 + 1 条越权抽查） | **待放行**，脚本 dry-run 通过，预计 10–25 分钟 |
