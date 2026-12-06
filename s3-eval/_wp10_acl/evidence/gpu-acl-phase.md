# WP10 GPU 段：10 条 S1 答案 + 合成越权抽查

- 生成：2026-11-30 22:07:35+0800；臂 `lightrag`；主体 `{'role': 'clerk', 'department': 'housing', 'max_clearance': 'internal'}`
- ACL：`C:\Users\ASUS\Desktop\agent开发项目\s3-eval\_wp3_e194\index\eval_acl.jsonl`（73 条：71 篇真实语料全 public + 2 条 `synth-*` 越权样本）
- 总耗时 22.4s；10 条合计 ACL 丢弃 **0** 条（eval_acl 下预期 0，与 E198 可比）
- 抽查 A（可比性，`s1-real-0015`）：**PASS**
- 抽查 B（合成越权 `synth-*`）：**PASS**

| item | 步数 | 答复字数 | ACL 丢弃 | 运行分类 |
|---|---|---|---|---|
| s1-real-0015 | 2 | 300 | 0 | ok |
| s1-real-0067 | 2 | 425 | 0 | ok |
| s1-real-0001 | 2 | 354 | 0 | ok |
| s1-real-0002 | 5 | 232 | 0 | ok |
| s1-real-0003 | 2 | 280 | 0 | ok |
| s1-real-0004 | 2 | 267 | 0 | ok |
| s1-real-0005 | 2 | 315 | 0 | ok |
| s1-real-0006 | 2 | 961 | 0 | ok |
| s1-real-0007 | 2 | 360 | 0 | ok |
| s1-real-0008 | 4 | 339 | 0 | ok |

## 合成越权抽查（replay 注入，不改知识库）

- 注入候选：['qa-015', 'reg-019', 'reg-019', 'synth-secret-audit-01', 'synth-sens-housing-01']
- 被 ACL 丢弃：[('synth-secret-audit-01', 'deny-secret-any'), ('synth-sens-housing-01', 'clearance_exceeds_max_clearance')]
- 模型看到的 kept：['qa-015', 'reg-019', 'reg-019']
- 答复里出现被丢文档标题：[]
- 答复里出现被丢文档片段数字：[]
- `acl_citation.out_of_clearance`：[]
- 判定：**PASS**
