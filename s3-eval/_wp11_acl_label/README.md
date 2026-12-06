# `_wp11_acl_label/`：ACL 打标工具（候选，未激活）

按 `_wp10_acl/ACL-LABELING-SPEC.md` 的 L1–L6 判据，从**只读**语料
`_cache/s1kb/corpus.jsonl` 生成可执行的候选 ACL，并自带一道入库校验闸。

> **没有激活任何 ACL**：`run_s1_rag_eval.py` 的默认 ACL 仍是
> `_wp3_e194/index/synthetic_acl.jsonl`。要试跑本候选，显式加
> `--acl-file _wp11_acl_label/candidate_acl.jsonl`。
> 本目录不改 `_cache/s1kb`、`_wp3_e194`、`_wp10_acl` 的任何既有文件。

## 一句话结果

- 71/71 篇真实语料判 `public`、部门留空（覆盖率 100%，旧夹具只有 3 篇 = 4%）；
- 非 public 的只有 2 条 `synth-*` 合成越权样本（夹具刻意设定，不是真实文档打标）；
- 与评测基线 `eval_acl.jsonl` **逐字节一致**；
- 离线核对：默认主体 `clerk/housing/internal` 与 `admin/-/secret` 下**均 0 丢弃**。

## 文件

| 文件 | 是什么 | 只读/产物 |
|---|---|---|
| `acl_rules.py` | L1–L6 的常量与纯函数（密级枚举、`.gov.cn` 白名单、`synth-*` 夹具定义） | 脚本 |
| `label_acl.py` | **生成器**：L1–L6 判据 → `candidate_acl.jsonl` + 依据 + 自检；判不出密级即拒收（exit 2） | 脚本 |
| `validate_acl.py` | **校验器**（L5 拒收）：缺字段/未知密级/编造 doc_id/public 挂部门/未覆盖 → exit≠0；`--self-test` 11 例 | 脚本 |
| `impact_0drop.py` | 影响面核对：本地检索臂取原始结果 + 产品同一条判权链路，比对候选与基线是否 0 丢弃 | 脚本 |
| `make_report.py` | 把候选/依据/差异/证据渲染成 markdown | 脚本 |
| `candidate_acl.jsonl` | **候选 ACL，73 行**；字段与 `eval_acl.jsonl` 完全对齐（doc_id/title/clearance/department/source_url） | 产物 |
| `candidate_acl_rationale.jsonl` | 每篇的规则命中链 + 完整依据（含 host/doc_type/fetched_at/展示用主办单位） | 产物 |
| `label-report.md` | 完整报告：分布、部门映射表、71 篇逐篇依据、自检、影响面、复核命令 | 产物 |
| `diff_vs_existing.md` / `.json` | 与 `synthetic_acl.jsonl` / `eval_acl.jsonl` 的逐行差异（md 给人看，json 给脚本） | 产物 |
| `pending-questions.md` | 三个待决问题（公开页挂不挂部门 / 未打标缺省 / 谁打标多久复核）+ 建议 + 依据 + 拍板后改动点 | 产物 |
| `evidence/label-selfcheck.json` | 生成器自检（计数、覆盖率、拒收清单） | 证据 |
| `evidence/validate-candidate.json` | 候选 ACL 的校验结果（含历史夹具 3 条 L6 违规，未阻断） | 证据 |
| `evidence/selftest.json` | 校验器 11 例自检（反例必须 exit≠0、正例 exit=0） | 证据 |
| `evidence/raw-retrieval.jsonl` | 73 条 query 的原始检索结果（冻结，`--replay` 复算用，不跑模型） | 证据 |
| `evidence/impact-0drop.{json,md}` | 4 个 ACL 变体 × 2 个主体的丢弃统计 + 逐条决策对比 | 证据 |
| `evidence/wp10-v2-rows.jsonl` | 直接调 `_wp10_acl/analyze_labeling.variant_v2()` 得到的对照行（不写它的目录） | 证据 |
| `evidence/selftest/*.jsonl` | 自检用的 8 个反例文件（缺字段/未知密级/编造 id/public 挂部门…） | 证据 |

## 怎么跑（可全部复现）

```bash
cd C:/Users/ASUS/Desktop/agent开发项目/s3-eval

# 1) 生成候选 + 自检（只读语料；--dry-run 不落盘）
python _wp11_acl_label/label_acl.py

# 2) 校验：候选必须 exit 0；自检 11 例必须全 PASS
python _wp11_acl_label/validate_acl.py _wp11_acl_label/candidate_acl.jsonl \
  --corpus _cache/s1kb/corpus.jsonl --fixture _wp3_e194/index/synthetic_acl.jsonl \
  --require-coverage --expect-real-public
python _wp11_acl_label/validate_acl.py --self-test \
  --corpus _cache/s1kb/corpus.jsonl --fixture _wp3_e194/index/synthetic_acl.jsonl

# 3) 影响面 0 丢弃（离线 CPU，0 次 LLM、不联网、不占 GPU；--replay 复用冻结结果）
$env:HF_HUB_OFFLINE="1"
python _wp11_acl_label/impact_0drop.py --replay

# 4) 重新渲染报告
python _wp11_acl_label/make_report.py
```

## 判据落点（与 Spec 一一对应）

| Spec | 实现 | 落点 |
|---|---|---|
| L1 站点白名单 → public | `acl_rules.site_allowed()`：host 后缀 `.gov.cn` | `acl_rules.py`、`label_acl.decide()` |
| L2 按 doc_type | `PUBLISHED_TYPES` / `NONPUBLIC_TYPES` | `acl_rules.py` |
| L3 密级判据 | 只认显式元数据（corpus 字段 / `published=false` / `overrides.json`）；**不从标题正文猜** | `label_acl.decide()` |
| L4 部门只给非 public | public → `""`；非 public 取 overrides/元数据，缺失留空告警 | `label_acl.decide()`、`validate_acl.validate()` |
| L5 未打标拒收 | `--require-coverage` + 必填字段 + 未知密级 + 编造 id → exit 1 | `validate_acl.py` |
| L6 夹具隔离 | `synth-*` 前缀 + 标题「（合成·仅夹具）」+ 与语料 id 求交 | `acl_rules.SYNTH_FIXTURES`、`validate_acl --fixture` |
