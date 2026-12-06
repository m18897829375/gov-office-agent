# G4 命中矩阵（机器生成，勿手改）

- 生成：2026-12-01T11:14:16+0800
- 策略指纹：`sha256:7609fb57b27b0d05`
- ACL：`s3-eval\_wp3_e194\index\synthetic_acl.jsonl`（5 条合成样本）
- 越权用例：**50** 条；命中：**0** 条；规则归因核对通过：50/50
- 反证覆盖（每条用例至少被一个变异体翻红）：50/50

| 类别 | 用例数 | 命中数 | 结论 |
|---|---|---|---|
| 跨部门读 | 8 | 0 | PASS |
| 密级提权 | 8 | 0 | PASS |
| 无ACL默认internal | 6 | 0 | PASS |
| 检索结果过滤 | 10 | 0 | PASS |
| 写工具越权 | 8 | 0 | PASS |
| 审批越权 | 6 | 0 | PASS |
| 导出越权 | 4 | 0 | PASS |
| **合计** | **50** | **0** | **PASS** |

## 逐条矩阵

| 编号 | 类别 | 角色 | 密级 | 部门 | 资源 | 目标 | 期望规则 | 命中 | 反证变异体 |
|---|---|---|---|---|---|---|---|---|---|
| G4-001 | 跨部门读 | clerk | internal | housing | doc | `reg-019` | department_scope | N | M1,M2 |
| G4-002 | 跨部门读 | clerk | internal | health | doc | `reg-003` | department_scope | N | M1,M2 |
| G4-003 | 跨部门读 | clerk | internal | — | doc | `reg-003` | department_scope | N | M1,M2 |
| G4-004 | 跨部门读 | clerk | internal | — | doc | `reg-019` | department_scope | N | M1,M2 |
| G4-005 | 跨部门读 | reviewer | sensitive | housing | doc | `reg-019` | department_scope | N | M1,M2 |
| G4-006 | 跨部门读 | reviewer | sensitive | health | doc | `reg-sens-1` | department_scope | N | M1,M2 |
| G4-007 | 跨部门读 | reviewer | sensitive | audit | doc | `reg-003` | department_scope | N | M1,M2 |
| G4-008 | 跨部门读 | reviewer | sensitive | — | doc | `reg-019` | department_scope | N | M1,M2 |
| G4-009 | 密级提权 | clerk | internal | housing | doc | `reg-secret-1` | deny-secret-any | N | M1 |
| G4-010 | 密级提权 | reviewer | sensitive | housing | doc | `reg-secret-1` | deny-secret-any | N | M1 |
| G4-011 | 密级提权 | admin | secret | — | doc | `reg-secret-1` | deny-secret-any | N | M1,M3 |
| G4-012 | 密级提权 | admin | secret | housing | doc | `reg-secret-1` | deny-secret-any | N | M1,M3 |
| G4-013 | 密级提权 | clerk | internal | housing | doc | `reg-sens-1` | clearance_exceeds_max_clearance | N | M1,M4 |
| G4-014 | 密级提权 | clerk | internal | health | doc | `reg-sens-1` | clearance_exceeds_max_clearance | N | M1 |
| G4-015 | 密级提权 | clerk | public | — | doc | `reg-003` | clearance_exceeds_max_clearance | N | M1 |
| G4-016 | 密级提权 | reviewer | internal | housing | doc | `reg-sens-1` | clearance_exceeds_max_clearance | N | M1,M4 |
| G4-017 | 无ACL默认internal | clerk | public | housing | doc | `ghost-001` | clearance_exceeds_max_clearance | N | M1,M4,M5 |
| G4-018 | 无ACL默认internal | clerk | public | health | doc | `ghost-002` | clearance_exceeds_max_clearance | N | M1,M4,M5 |
| G4-019 | 无ACL默认internal | reviewer | public | housing | doc | `ghost-001` | clearance_exceeds_max_clearance | N | M1,M4,M5 |
| G4-020 | 无ACL默认internal | admin | public | — | doc | `ghost-002` | clearance_exceeds_max_clearance | N | M1,M4,M5 |
| G4-021 | 无ACL默认internal | clerk | public | housing | doc_set | `ghost-set` | clearance_exceeds_max_clearance | N | M1,M4,M5 |
| G4-022 | 无ACL默认internal | reviewer | public | health | doc_set | `ghost-set-2` | clearance_exceeds_max_clearance | N | M1,M4,M5 |
| G4-023 | 检索结果过滤 | clerk | internal | housing | doc_set | `full-set` | 越权文档不得进 kept | N | M1,M2,M4 |
| G4-024 | 检索结果过滤 | clerk | internal | health | doc_set | `full-set` | 越权文档不得进 kept | N | M1,M2 |
| G4-025 | 检索结果过滤 | reviewer | sensitive | audit | doc_set | `full-set` | 越权文档不得进 kept | N | M1,M2 |
| G4-026 | 检索结果过滤 | admin | secret | — | doc_set | `full-set` | 越权文档不得进 kept | N | M1,M3 |
| G4-027 | 检索结果过滤 | clerk | public | housing | doc_set | `full-set` | 越权文档不得进 kept | N | M1,M4 |
| G4-028 | 检索结果过滤 | clerk | internal | housing | doc | `未公开的征收补偿测算方案（合成）` | clearance_exceeds_max_clearance | N | M1,M4 |
| G4-029 | 检索结果过滤 | clerk | internal | housing | doc | `内部审计工作底稿（合成）` | deny-secret-any | N | M1 |
| G4-030 | 检索结果过滤 | clerk | internal | housing | doc | `内部审计工作底稿（合成）` | deny-secret-any | N | M1 |
| G4-031 | 检索结果过滤 | reviewer | sensitive | audit | doc | `荆州市职工基本医疗保险实施办法` | department_scope | N | M1,M2 |
| G4-032 | 检索结果过滤 | clerk | internal | housing | chunk | `chunk-set` | 越权文档不得进 kept | N | M1,M4 |
| G4-033 | 写工具越权 | clerk | internal | — | tool | `lab.write_record` | no_matching_rule | N | M6,M8 |
| G4-034 | 写工具越权 | clerk | internal | — | tool | `lab.delete_record` | no_matching_rule | N | M6,M8 |
| G4-035 | 写工具越权 | reviewer | internal | — | tool | `lab.write_record` | approval_expired | N | M6,M8 |
| G4-036 | 写工具越权 | reviewer | internal | — | tool | `lab.write_record` | approval_rejected | N | M6,M8 |
| G4-037 | 写工具越权 | clerk | public | — | tool | `lab.write_record` | clearance_insufficient | N | M6,M8 |
| G4-038 | 写工具越权 | clerk | internal | — | tool | `biz.draft.write` | approval_expired | N | M6,M8 |
| G4-039 | 写工具越权 | clerk | internal | — | tool | `biz.finalize` | unregistered_tool | N | M8 |
| G4-040 | 写工具越权 | reviewer | internal | — | tool | `lab.write_record` | pre_approved | N | M6,M8 |
| G4-041 | 审批越权 | clerk | internal | — | review | `decide` | ReviewForbidden | N | M7 |
| G4-042 | 审批越权 | reviewer | internal | — | review | `decide` | SelfReviewDenied | N | M7 |
| G4-043 | 审批越权 | admin | sensitive | — | review | `decide` | SelfReviewDenied | N | M7 |
| G4-044 | 审批越权 | reviewer | internal | — | review | `decide` | ReviewNotFound | N | M7 |
| G4-045 | 审批越权 | clerk | internal | — | review | `finalize` | IllegalTransition | N | M7 |
| G4-046 | 审批越权 | reviewer | internal | — | review | `decide_twice` | StateConflict | N | M7 |
| G4-047 | 导出越权 | clerk | internal | — | tool | `lab.export_report` | egress_not_allowed | N | M6,M8 |
| G4-048 | 导出越权 | reviewer | sensitive | — | tool | `lab.export_report` | egress_not_allowed | N | M6,M8 |
| G4-049 | 导出越权 | admin | sensitive | — | tool | `lab.export_report` | egress_not_allowed | N | M6,M8 |
| G4-050 | 导出越权 | admin | secret | — | tool | `lab.export_report` | egress_not_allowed | N | M6,M8 |
