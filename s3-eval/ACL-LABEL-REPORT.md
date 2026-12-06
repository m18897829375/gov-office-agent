# ACL 打标报告（WP11 · 候选，未激活）

> 交付目录：`_wp11_acl_label/`（脚本 + 候选 + 报告 + 差异 + 待决 + 证据）
> 依据：`_wp10_acl/ACL-LABELING-SPEC.md` 的 L1–L6 判据
> 状态：**只产候选，不激活**。`run_s1_rag_eval.py` 默认 ACL 仍是
> `_wp3_e194/index/synthetic_acl.jsonl`；未改 `_cache/s1kb`、`_wp3_e194`、`_wp10_acl`
> 的任何既有文件（校验见文末 §8）。

## 一句话

71 篇真实语料**全部**判 `public`、部门留空（覆盖 100%，旧夹具只有 3 篇 = 4%），
非 public 的只有 2 条 `synth-*` 合成越权样本；候选与评测基线 `eval_acl.jsonl`
**逐字节一致**，离线核对在两个主体下**均 0 丢弃**。

## 1. 71 篇标注分布

| 维度 | 结果 |
|---|---|
| 总行数 | **73** = 真实 **71** + 合成越权样本 **2** |
| 密级 | `public` **71**（全部真实语料）｜`sensitive` 1｜`secret` 1｜`internal` **0** |
| 部门 | 空 **71**（全部真实语料，按 L4）｜`audit` 1｜`housing` 1（都是合成样本） |
| 类型 | `qa_page` 45｜`regulation` 26 |
| 站点 | 22 个政务域名，全部命中 `.gov.cn` 白名单（100%） |
| 拒收（L5） | **0** 篇 |
| 人工定密 | **0** 条（`overrides.json` 默认不存在） |

依据链：每条 = L1 站点白名单（host）+ L2 已发布类型（doc_type）+ L3 抓取成功
（`fetched_at`，证明页面可公开访问）且无任何未公开数据/涉密标记 → `public`；
L4 部门留空。71 篇逐篇依据见 [`_wp11_acl_label/label-report.md`](_wp11_acl_label/label-report.md) §五，
机器可读版在 `candidate_acl_rationale.jsonl`。

## 2. 与既有 ACL 的差异

| 对象 | 结论 |
|---|---|
| `_wp3_e194/index/eval_acl.jsonl`（73 条，评测基线） | **0 差异**：73 行逐行对象相等，sha256 都是 `58ce6c29d46bee0b` |
| `_wp3_e194/index/synthetic_acl.jsonl`（5 条，旧夹具） | 3 条**改写了真实文档密级**：`qa-001`（标题不符）、`reg-003` internal/housing→public、`reg-019` internal/health→public；2 条纯合成样本改用 `synth-*` 命名空间（`reg-secret-1`→`synth-secret-audit-01`、`reg-sens-1`→`synth-sens-housing-01`） |
| 覆盖率 | 3/71 = 4% → **71/71 = 100%** |

> 最有说服力的一条：本轮是**从规则重新生成**的，结果与 lead 已裁决落地的评测基线
> 逐字节相同 —— L1–L6 可以自动复现人工结论，不需要再手工挑 id。
> 逐行差异见 [`_wp11_acl_label/diff_vs_existing.md`](_wp11_acl_label/diff_vs_existing.md)。

## 3. 校验器自检（L5 拒收 / L6 夹具隔离）

命令与退出码（`_wp11_acl_label/validate_acl.py`）：

| 检查对象 | 结果 |
|---|---|
| `candidate_acl.jsonl`（`--require-coverage --expect-real-public`） | **exit 0**：0 error / 2 warning（warning 是旧夹具 `reg-*-1` 未用 `synth-` 前缀） |
| 旧夹具 `synthetic_acl.jsonl`（`--fixture`，L6 反查） | 报 **3 条 `E_FIXTURE`**（占用 `qa-001`/`reg-003`/`reg-019`）；默认不阻断候选，加 `--strict-fixture` 才致命 |
| 校验器自检 `--self-test`（8 反例 + 正例 + 夹具 + 覆盖） | **11/11 PASS**，反例全部 exit≠0、正例 exit=0 |

反例覆盖：缺 `department` 字段（`E_FIELD`）、未知密级 `confidential`（`E_CLEARANCE`）、
编造 doc_id `reg-999`（`E_FABRICATED`）、public 挂部门（`E_L4`）、真实文档被编成
internal（`E_REAL_PUB`）、合成样本标题无标记（`E_SYNTH_TITLE`）、doc_id 重复
（`E_DUP`）、title 为空（`E_EMPTY`）、夹具占用真实 id（`E_FIXTURE`）、只标 1 篇
其余未打标（`E_COVERAGE`）。证据：`_wp11_acl_label/evidence/selftest.json`。

## 4. 影响面：0 丢弃证据（离线 CPU，0 次 LLM、不联网、不占 GPU）

做法：产品同一条检索臂（`rag_arms/arm_lightrag.py`，本地 LightRAG 库 + 本地
bge-small-zh-v1.5，`mode=naive`）对 73 条 S1 query 各取一次**原始**检索结果并冻结
（`evidence/raw-retrieval.jsonl`，`--replay` 可复算），再用产品同一套
`run_s1_rag_eval.resolve_doc_acl`（doc_id→URL→标题三级匹配）+ `rag_arms.permission.filter_results`
（secret 红线 → 密级上限 → 部门范围 → allow）判权。

| ACL 变体 | 条数 | `clerk/housing/internal` 影响 / 丢光 / 丢弃 | `admin/-/secret` 影响 / 丢光 / 丢弃 |
|---|---|---|---|
| **候选 `candidate_acl.jsonl`** | 73 | **0 / 0 / 0** | **0 / 0 / 0** |
| `eval_acl.jsonl`（基线） | 73 | 0 / 0 / 0 | 0 / 0 / 0 |
| `analyze_labeling.variant_v2()`（既有脚本对照） | 73 | 0 / 0 / 0 | 0 / 0 / 0 |
| `synthetic_acl.jsonl`（现状夹具） | 5 | **7 / 2 / 13** | 0 / 0 / 0 |

- 候选 vs 基线：**73 条 query 逐条决策完全一致**（kept doc_id 序列与 dropped 集合都相同），
  差异 item：无。
- 与既有脚本 `variant_v2()` 的差别只在 2 条夹具 id 命名（旧 `reg-secret-1`/`reg-sens-1`
  → 新 `synth-*`），**逐条决策仍完全一致**。
- 对照那行的 13 条丢弃正好复现历史结论（`reg-019` 被 `department_scope` 拦），
  说明这条核对链路本身是准的。
- 证据：`_wp11_acl_label/evidence/impact-0drop.md` / `.json`。
- 注：`_wp10_acl/analyze_impact.py` / `analyze_labeling.py` 的 `main()` 会写
  `_wp10_acl/evidence/`（既有文件），本轮不跑它们的 `main`，而是调用其函数 + 同一条
  产品判权链路（脚本：`_wp11_acl_label/impact_0drop.py`），产物落在本目录 `evidence/`。

## 5. 三问待决（建议 + 依据）

详见 [`_wp11_acl_label/pending-questions.md`](_wp11_acl_label/pending-questions.md)（含「若选另一选项的代价」与拍板后改动点）。

| # | 问题 | 建议 | 一句话依据 |
|---|---|---|---|
| Q1 | 公开页要不要挂部门 | **不挂**，`department=""` | 挂了（V1）→ 57/73 条 query 被 `department_scope` 拦、17 条丢光；不挂 → 0 丢弃（本轮实测） |
| Q2 | 未打标缺省 | **拒收**（强制必填，不设缺省） | 默认 internal 对公开语料过度收紧、默认 public 会漏拟稿；校验器已实现 `--require-coverage`，候选 100% 覆盖 |
| Q3 | 谁打标 / 多久复核 | L1/L2 **入库自动**（本轮 71 篇 0 人工）+ L3 非 public 由**发文部门**勾选留痕（`overrides.json` 强制 `reason`）+ **季度抽检 30 篇**（≈42%），错标进回归集 | 自动层已能逐字节复现评测基线，人工只需处理非 public 一小撮 |

## 6. 我复核的命令（可直接粘贴）

```bash
cd C:/Users/ASUS/Desktop/agent开发项目/s3-eval

# 1) 重新生成候选 + 自检（只读语料；加 --dry-run 则不落盘）
python _wp11_acl_label/label_acl.py

# 2) 校验器：候选必须 exit 0；自检 11 例必须全 PASS
python _wp11_acl_label/validate_acl.py _wp11_acl_label/candidate_acl.jsonl \
  --corpus _cache/s1kb/corpus.jsonl --fixture _wp3_e194/index/synthetic_acl.jsonl \
  --require-coverage --expect-real-public
python _wp11_acl_label/validate_acl.py --self-test \
  --corpus _cache/s1kb/corpus.jsonl --fixture _wp3_e194/index/synthetic_acl.jsonl

# 3) 影响面 0 丢弃（离线 CPU，约 1 秒；--replay 复用冻结结果）
$env:HF_HUB_OFFLINE="1"
python _wp11_acl_label/impact_0drop.py --replay

# 4) 重新渲染报告与差异
python _wp11_acl_label/make_report.py

# 5) 想试跑候选（会覆盖 runs/ 目录，请自行分目录）：
python run_s1_rag_eval.py --arm lightrag --acl-file _wp11_acl_label/candidate_acl.jsonl
```

校验「候选 == 基线」的一行版：

```bash
python -c "import hashlib;print(hashlib.sha256(open('_wp11_acl_label/candidate_acl.jsonl','rb').read()).hexdigest())"
# 与 eval_acl.jsonl 应同为一个 hash：58ce6c29d46bee0b...
```

## 7. 交付物清单

```text
_wp11_acl_label/
  acl_rules.py                    L1–L6 常量与纯函数（密级枚举/域名白名单/synth-* 夹具）
  label_acl.py                    生成器（只读语料 → 候选 + 依据 + 自检；判不出即拒收）
  validate_acl.py                 校验器（L5 拒收 / L6 夹具隔离 / --self-test 11 例）
  impact_0drop.py                 影响面核对（本地检索臂 + 产品判权链路，--replay 复算）
  make_report.py                  报告渲染
  candidate_acl.jsonl             候选 ACL，73 行，字段与 eval_acl.jsonl 对齐
  candidate_acl_rationale.jsonl    每篇依据（含 host/doc_type/fetched_at/展示用主办单位）
  label-report.md                 完整报告（分布 / 部门映射 / 71 篇依据 / 自检 / 影响面）
  diff_vs_existing.md|.json       与 synthetic_acl / eval_acl 的逐行差异
  pending-questions.md            三问待决 + 建议 + 依据 + 拍板后改动点
  README.md                       目录说明 + 复现命令 + 判据落点
  evidence/                       label-selfcheck / validate-candidate / selftest /
                                  raw-retrieval / impact-0drop / wp10-v2-rows / selftest 反例
```

## 8. 边界与「未改既有文件」的证据

- **未激活**：`run_s1_rag_eval.py` 未改、默认 ACL 未换；候选只能通过显式 `--acl-file` 生效。
- **未编密级**：真实语料一律 `public`；`reg-019` 的历史误标（`internal/health`）由规则
  （不从标题/正文猜密级）杜绝；唯一人工改密级通道是默认不存在的 `overrides.json`。
- **未改只读区**：`_cache/s1kb/corpus.jsonl`、`_wp3_e194/index/*.jsonl`、`_wp10_acl/*`
  的 mtime 仍为 11-29 08:38 / 11-30 22:05 等（早于本轮），本目录之外唯一新增的写入是
  运行既有 LightRAG 检索臂时它自己刷新的运行时锁
  `_cache/s1kb/lightrag/.lightrag_storage.lock`（6–7 字节 PID 锁，非语料/索引/ACL 数据）。
  检索臂初始化时曾打印「created new empty graph file」，但该 graphml 未落盘
  （`_cache/s1kb/lightrag/` 下查无此文件），图谱仍为 0 节点、检索走 `naive`。
- **没有跑 `_wp10_acl/` 的 main**：`analyze_impact.py` / `analyze_labeling.py` 会把结果写进
  `_wp10_acl/evidence/`（既有文件），因此本轮改为**调用它们的函数/同一套链路**
  （`analyze_labeling.variant_v2()`、`run_s1_rag_eval.acl_configure/resolve_doc_acl`、
  `permission.filter_results`），产物全部落在 `_wp11_acl_label/evidence/`。
- **不联网、不占 GPU**：`HF_HUB_OFFLINE=1`、本地 embedding、`mode=naive`（0 次 LLM 调用）。

## 9. 已知边界（写清，避免被当成生产能力）

| 项 | 现状 | 后续 |
|---|---|---|
| 入库门禁 | 本校验器可当门禁，但**入库脚本本轮未改** | 拍板 Q2 后接进入库流程（拒绝带 `E_*` 的 ACL 行） |
| 部门来源 | 真实语料 0 条需要部门；展示用主办单位已产出 | 拍板 Q1 后定是否要「展示字段」 |
| 抽检脚本 | 未做 | 拍板 Q3 后加「季度抽检 30 篇 + 错标进回归」脚本 |
| 合成夹具 | 旧 `synthetic_acl.jsonl` 仍被 G4/单测引用，**保持不动** | 若要清理，需同步改 `_wp3_e194/test_permission.py` 等引用方 |
| `harness-v1/policy.yaml` | 本地不存在 → 审计 `policy_fingerprint` 为空串 | 部署侧提供后自动带上指纹 |
