# 候选 ACL 与既有 ACL 的差异

- 生成：2026-11-30 23:07:37+0800
- 候选：`_wp11_acl_label/candidate_acl.jsonl`（73 行）
- 基线：`_wp3_e194/index/eval_acl.jsonl`（73 行，sha256 `58ce6c29d46bee0b`）
- 旧夹具：`_wp3_e194/index/synthetic_acl.jsonl`（5 行，sha256 `2e970e23d933cf1e`，**保持不动**）

> 候选与 `eval_acl.jsonl` 逐字节一致；相对旧夹具的差异全部来自「不再给真实文档编密级 + 夹具改用 synth-* 命名空间」。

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

