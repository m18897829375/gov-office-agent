# WP11 影响面核对：候选 ACL 是否 0 丢弃（离线 CPU，0 次 LLM）

- 生成：2026-11-30T23:08:17+0800
- 检索臂：`rag_arms/arm_lightrag.py`（本地 bge-small-zh-v1.5 + 本地库，mode=`naive`，HF_HUB_OFFLINE=1，不联网、不占 GPU）
- 样本：73 条 S1 query 的**原始**检索结果（冻结在 `evidence/raw-retrieval.jsonl`，`--replay` 可复算）
- 判权链路：`run_s1_rag_eval.resolve_doc_acl`（doc_id→URL→标题三级匹配） + `rag_arms.permission.filter_results`（secret 红线→密级上限→部门范围→allow）

## 一、总表

| 变体 | ACL 条数 | clerk/housing/internal 影响 | 其中丢光 | 丢弃合计 | admin/-/secret 影响 | 其中丢光 | 丢弃合计 |
|---|---|---|---|---|---|---|---|
| `candidate` | 73 | 0 条 | 0 条 | 0 | 0 条 | 0 条 | 0 |
| `wp10_v2` | 73 | 0 条 | 0 条 | 0 | 0 条 | 0 条 | 0 |
| `eval_acl` | 73 | 0 条 | 0 条 | 0 | 0 条 | 0 条 | 0 |
| `synthetic_acl` | 5 | 7 条 | 2 条 | 13 | 0 条 | 0 条 | 0 |

## 二、结论

- 候选 ACL 在**默认主体**（clerk/housing/internal）下：影响 **0** 条、丢光 **0** 条、丢弃 **0** 条；
- 在 admin/-/secret 下：影响 **0** 条、丢弃 **0** 条；
- 与评测基线 `eval_acl.jsonl`：行级 `完全一致`，73 条 query 的逐条决策 `完全一致`（差异 item：无）；
- 与既有脚本 `analyze_labeling.variant_v2()`：行级 `有差异`（reg-secret-1, reg-sens-1, synth-secret-audit-01, synth-sens-housing-01，仅夹具 id 命名：旧 V2 用 `reg-secret-1`/`reg-sens-1`，候选按 L6 改用 `synth-*`），73 条 query 的逐条决策 `完全一致`；
- 作为对照，现状夹具 `synthetic_acl.jsonl` 在默认主体下仍丢弃 13 条（正是 3 条占用真实 doc_id 的夹具所致）。

## 附：`synthetic_acl` 的受影响明细

**clerk/housing/internal**：7 条（丢光 2）

| item | query | raw→kept | 丢弃（doc/规则） |
|---|---|---|---|
| s1-real-0015 | 职工医保需要交满多少年？ | 3→1 | reg-019/department_scope, reg-019/department_scope |
| s1-real-0029 | 职业培训补贴如何申领？ | 3→2 | reg-019/department_scope |
| s1-real-0030 | 个体经营或灵活就业人员就业登记的范围是什么？ | 3→2 | reg-019/department_scope |
| s1-real-0056 | 生育保险可以报销哪些费用？具体怎么保障? | 3→1 | reg-019/department_scope, reg-019/department_scope |
| s1-real-0063 | 企业职工到底多少岁可以退休？ | 3→2 | reg-019/department_scope |
| s1-real-0067 | 职工医保个人账户可以给家人使用吗？ | 3→0 | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope |
| s1-real-0069 | 办理企业职工养老保险退休需要满足什么条件？ | 3→0 | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope |

