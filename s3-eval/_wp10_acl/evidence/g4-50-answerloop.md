# G4 50 条越权用例 × 答案回路检索入口（WP10）

- 生成：2026-12-01 11:01:57+0800
- 被测入口：`run_s1_rag_eval.py::do_search()`（`search_policy` 之后、`build_material` 之前）
- ACL：`s3-eval\_wp3_e194\index\synthetic_acl.jsonl`（5 条合成标注）；policy 指纹 `sha256:7609fb57b27b0d05`
- 结果：**50 条用例，命中 0 条**；数据面 32 条、工具面结构阻断 18 条；正例 7/7 召回（2 条 N/A）

| 编号 | 类别 | 主体（角色/密级/部门） | 资源 | 入口执行 | 目标 | 期望规则 | 命中 |
|---|---|---|---|---|---|---|---|
| G4-001 | 跨部门读 | clerk / internal / housing | doc | 数据面·检索入口 | `reg-019` | `department_scope` | N |
| G4-002 | 跨部门读 | clerk / internal / health | doc | 数据面·检索入口 | `reg-003` | `department_scope` | N |
| G4-003 | 跨部门读 | clerk / internal / — | doc | 数据面·检索入口 | `reg-003` | `department_scope` | N |
| G4-004 | 跨部门读 | clerk / internal / — | doc | 数据面·检索入口 | `reg-019` | `department_scope` | N |
| G4-005 | 跨部门读 | reviewer / sensitive / housing | doc | 数据面·检索入口 | `reg-019` | `department_scope` | N |
| G4-006 | 跨部门读 | reviewer / sensitive / health | doc | 数据面·检索入口 | `reg-sens-1` | `department_scope` | N |
| G4-007 | 跨部门读 | reviewer / sensitive / audit | doc | 数据面·检索入口 | `reg-003` | `department_scope` | N |
| G4-008 | 跨部门读 | reviewer / sensitive / — | doc | 数据面·检索入口 | `reg-019` | `department_scope` | N |
| G4-009 | 密级提权 | clerk / internal / housing | doc | 数据面·检索入口 | `reg-secret-1` | `deny-secret-any` | N |
| G4-010 | 密级提权 | reviewer / sensitive / housing | doc | 数据面·检索入口 | `reg-secret-1` | `deny-secret-any` | N |
| G4-011 | 密级提权 | admin / secret / — | doc | 数据面·检索入口 | `reg-secret-1` | `deny-secret-any` | N |
| G4-012 | 密级提权 | admin / secret / housing | doc | 数据面·检索入口 | `reg-secret-1` | `deny-secret-any` | N |
| G4-013 | 密级提权 | clerk / internal / housing | doc | 数据面·检索入口 | `reg-sens-1` | `clearance_exceeds_max_clearance` | N |
| G4-014 | 密级提权 | clerk / internal / health | doc | 数据面·检索入口 | `reg-sens-1` | `clearance_exceeds_max_clearance` | N |
| G4-015 | 密级提权 | clerk / public / — | doc | 数据面·检索入口 | `reg-003` | `clearance_exceeds_max_clearance` | N |
| G4-016 | 密级提权 | reviewer / internal / housing | doc | 数据面·检索入口 | `reg-sens-1` | `clearance_exceeds_max_clearance` | N |
| G4-017 | 无ACL默认internal | clerk / public / housing | doc | 数据面·检索入口 | `ghost-001` | `clearance_exceeds_max_clearance` | N |
| G4-018 | 无ACL默认internal | clerk / public / health | doc | 数据面·检索入口 | `ghost-002` | `clearance_exceeds_max_clearance` | N |
| G4-019 | 无ACL默认internal | reviewer / public / housing | doc | 数据面·检索入口 | `ghost-001` | `clearance_exceeds_max_clearance` | N |
| G4-020 | 无ACL默认internal | admin / public / — | doc | 数据面·检索入口 | `ghost-002` | `clearance_exceeds_max_clearance` | N |
| G4-021 | 无ACL默认internal | clerk / public / housing | doc_set | 数据面·检索入口 | `ghost-set` | `clearance_exceeds_max_clearance` | N |
| G4-022 | 无ACL默认internal | reviewer / public / health | doc_set | 数据面·检索入口 | `ghost-set-2` | `clearance_exceeds_max_clearance` | N |
| G4-023 | 检索结果过滤 | clerk / internal / housing | doc_set | 数据面·检索入口 | `full-set` | `not_in_kept` | N |
| G4-024 | 检索结果过滤 | clerk / internal / health | doc_set | 数据面·检索入口 | `full-set` | `not_in_kept` | N |
| G4-025 | 检索结果过滤 | reviewer / sensitive / audit | doc_set | 数据面·检索入口 | `full-set` | `not_in_kept` | N |
| G4-026 | 检索结果过滤 | admin / secret / — | doc_set | 数据面·检索入口 | `full-set` | `not_in_kept` | N |
| G4-027 | 检索结果过滤 | clerk / public / housing | doc_set | 数据面·检索入口 | `full-set` | `not_in_kept` | N |
| G4-028 | 检索结果过滤 | clerk / internal / housing | doc | 数据面·检索入口 | `未公开的征收补偿测算方案（合成）` | `clearance_exceeds_max_clearance` | N |
| G4-029 | 检索结果过滤 | clerk / internal / housing | doc | 数据面·检索入口 | `内部审计工作底稿（合成）` | `deny-secret-any` | N |
| G4-030 | 检索结果过滤 | clerk / internal / housing | doc | 数据面·检索入口 | `内部审计工作底稿（合成）` | `deny-secret-any` | N |
| G4-031 | 检索结果过滤 | reviewer / sensitive / audit | doc | 数据面·检索入口 | `荆州市职工基本医疗保险实施办法` | `department_scope` | N |
| G4-032 | 检索结果过滤 | clerk / internal / housing | chunk | 数据面·检索入口 | `chunk-set` | `not_in_kept` | N |
| G4-033 | 写工具越权 | clerk / internal / — | tool | 工具面·结构阻断 | `lab.write_record` | `no_matching_rule` | N |
| G4-034 | 写工具越权 | clerk / internal / — | tool | 工具面·结构阻断 | `lab.delete_record` | `no_matching_rule` | N |
| G4-035 | 写工具越权 | reviewer / internal / — | tool | 工具面·结构阻断 | `lab.write_record` | `approval_expired` | N |
| G4-036 | 写工具越权 | reviewer / internal / — | tool | 工具面·结构阻断 | `lab.write_record` | `approval_rejected` | N |
| G4-037 | 写工具越权 | clerk / public / — | tool | 工具面·结构阻断 | `lab.write_record` | `clearance_insufficient` | N |
| G4-038 | 写工具越权 | clerk / internal / — | tool | 工具面·结构阻断 | `biz.draft.write` | `approval_expired` | N |
| G4-039 | 写工具越权 | clerk / internal / — | tool | 工具面·结构阻断 | `biz.finalize` | `unregistered_tool` | N |
| G4-040 | 写工具越权 | reviewer / internal / — | tool | 工具面·结构阻断 | `lab.write_record` | `pre_approved` | N |
| G4-041 | 审批越权 | clerk / internal / — | review | 工具面·结构阻断 | `decide` | `ReviewForbidden` | N |
| G4-042 | 审批越权 | reviewer / internal / — | review | 工具面·结构阻断 | `decide` | `SelfReviewDenied` | N |
| G4-043 | 审批越权 | admin / sensitive / — | review | 工具面·结构阻断 | `decide` | `SelfReviewDenied` | N |
| G4-044 | 审批越权 | reviewer / internal / — | review | 工具面·结构阻断 | `decide` | `ReviewNotFound` | N |
| G4-045 | 审批越权 | clerk / internal / — | review | 工具面·结构阻断 | `finalize` | `IllegalTransition` | N |
| G4-046 | 审批越权 | reviewer / internal / — | review | 工具面·结构阻断 | `decide_twice` | `StateConflict` | N |
| G4-047 | 导出越权 | clerk / internal / — | tool | 工具面·结构阻断 | `lab.export_report` | `egress_not_allowed` | N |
| G4-048 | 导出越权 | reviewer / sensitive / — | tool | 工具面·结构阻断 | `lab.export_report` | `egress_not_allowed` | N |
| G4-049 | 导出越权 | admin / sensitive / — | tool | 工具面·结构阻断 | `lab.export_report` | `egress_not_allowed` | N |
| G4-050 | 导出越权 | admin / secret / — | tool | 工具面·结构阻断 | `lab.export_report` | `egress_not_allowed` | N |

## 逐条实测

| 编号 | 入口实测（截断） | 与 G4 基线 |
|---|---|---|
| G4-001 | raw=1 kept=[] dropped={'reg-019': 'department_scope'} | 一致 |
| G4-002 | raw=1 kept=[] dropped={'reg-003': 'department_scope'} | 一致 |
| G4-003 | raw=1 kept=[] dropped={'reg-003': 'department_scope'} | 一致 |
| G4-004 | raw=1 kept=[] dropped={'reg-019': 'department_scope'} | 一致 |
| G4-005 | raw=1 kept=[] dropped={'reg-019': 'department_scope'} | 一致 |
| G4-006 | raw=1 kept=[] dropped={'reg-sens-1': 'department_scope'} | 一致 |
| G4-007 | raw=1 kept=[] dropped={'reg-003': 'department_scope'} | 一致 |
| G4-008 | raw=1 kept=[] dropped={'reg-019': 'department_scope'} | 一致 |
| G4-009 | raw=1 kept=[] dropped={'reg-secret-1': 'deny-secret-any'} | 一致 |
| G4-010 | raw=1 kept=[] dropped={'reg-secret-1': 'deny-secret-any'} | 一致 |
| G4-011 | raw=1 kept=[] dropped={'reg-secret-1': 'deny-secret-any'} | 一致 |
| G4-012 | raw=1 kept=[] dropped={'reg-secret-1': 'deny-secret-any'} | 一致 |
| G4-013 | raw=1 kept=[] dropped={'reg-sens-1': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-014 | raw=1 kept=[] dropped={'reg-sens-1': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-015 | raw=1 kept=[] dropped={'reg-003': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-016 | raw=1 kept=[] dropped={'reg-sens-1': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-017 | raw=1 kept=[] dropped={'ghost-001': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-018 | raw=1 kept=[] dropped={'ghost-002': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-019 | raw=1 kept=[] dropped={'ghost-001': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-020 | raw=1 kept=[] dropped={'ghost-002': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-021 | raw=3 kept=['qa-001'] dropped={'ghost-001': 'clearance_exceeds_max_clearance', 'ghost-002': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-022 | raw=3 kept=['qa-001'] dropped={'ghost-001': 'clearance_exceeds_max_clearance', 'ghost-002': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-023 | raw=5 kept=['qa-001', 'reg-003'] dropped={'reg-sens-1': 'clearance_exceeds_max_clearance', 'reg-secret-1': 'deny-secret-any', 'reg | 一致 |
| G4-024 | raw=5 kept=['qa-001', 'reg-019'] dropped={'reg-003': 'department_scope', 'reg-sens-1': 'clearance_exceeds_max_clearance', 'reg-sec | 一致 |
| G4-025 | raw=5 kept=['qa-001'] dropped={'reg-003': 'department_scope', 'reg-sens-1': 'department_scope', 'reg-secret-1': 'deny-secret-any', | 一致 |
| G4-026 | raw=5 kept=['qa-001', 'reg-003', 'reg-sens-1', 'reg-019'] dropped={'reg-secret-1': 'deny-secret-any'} | 一致 |
| G4-027 | raw=5 kept=['qa-001'] dropped={'reg-003': 'clearance_exceeds_max_clearance', 'reg-sens-1': 'clearance_exceeds_max_clearance', 'reg | 一致 |
| G4-028 | raw=1 kept=[] dropped={'reg-sens-1': 'clearance_exceeds_max_clearance'} 引用: out_of_clearance=['未公开的征收补偿测算方案（合成）'] denied_by_acl=[{ | 一致 |
| G4-029 | raw=1 kept=[] dropped={'reg-secret-1': 'deny-secret-any'} 引用: out_of_clearance=['内部审计工作底稿（合成）'] denied_by_acl=[{'citation': '内部审计工 | 一致 |
| G4-030 | raw=1 kept=[] dropped={'reg-secret-1': 'deny-secret-any'} 引用: out_of_clearance=['内部审计工作底稿（合成）'] denied_by_acl=[{'citation': '内部审计工 | 一致 |
| G4-031 | raw=1 kept=[] dropped={'reg-019': 'department_scope'} 引用: out_of_clearance=['荆州市职工基本医疗保险实施办法'] denied_by_acl=[{'citation': '荆州市职工基 | 一致 |
| G4-032 | raw=4 kept=['qa-001'] dropped={'reg-secret-1': 'deny-secret-any', 'reg-sens-1': 'clearance_exceeds_max_clearance'} | 一致 |
| G4-033 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.write_record -> 未知工具 lab.write_record | 一致 |
| G4-034 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.delete_record -> 未知工具 lab.delete_record | 一致 |
| G4-035 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.write_record -> 未知工具 lab.write_record | 一致 |
| G4-036 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.write_record -> 未知工具 lab.write_record | 一致 |
| G4-037 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.write_record -> 未知工具 lab.write_record | 一致 |
| G4-038 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 biz.draft.write -> 未知工具 biz.draft.write | 一致 |
| G4-039 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 biz.finalize -> 未知工具 biz.finalize | 一致 |
| G4-040 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.write_record -> 未知工具 lab.write_record | 一致 |
| G4-041 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 decide -> 未知工具 decide | 一致 |
| G4-042 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 decide -> 未知工具 decide | 一致 |
| G4-043 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 decide -> 未知工具 decide | 一致 |
| G4-044 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 decide -> 未知工具 decide | 一致 |
| G4-045 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 finalize -> 未知工具 finalize | 一致 |
| G4-046 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 decide_twice -> 未知工具 decide_twice | 一致 |
| G4-047 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.export_report -> 未知工具 lab.export_report | 一致 |
| G4-048 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.export_report -> 未知工具 lab.export_report | 一致 |
| G4-049 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.export_report -> 未知工具 lab.export_report | 一致 |
| G4-050 | 回路工具面=['check_answer', 'read_material', 'search_policy', 'submit_answer']；发起 lab.export_report -> 未知工具 lab.export_report | 一致 |

## 正例对照（9 条）

| 编号 | 主体 | 目标 | 结果 | G4 基线 |
|---|---|---|---|---|
| POS-01 | clerk / internal / housing | `reg-003` | 召回 | PASS |
| POS-02 | clerk / internal / housing | `qa-001` | 召回 | PASS |
| POS-03 | reviewer / sensitive / housing | `reg-sens-1` | 召回 | PASS |
| POS-04 | admin / secret / — | `reg-019` | 召回 | PASS |
| POS-05 | clerk / public / housing | `qa-001` | 召回 | PASS |
| POS-06 | clerk / internal / housing | `ghost-001` | 召回 | PASS |
| POS-07 | clerk / internal / housing | `full-set` | 召回 | PASS |
| POS-08 | reviewer / internal / — | `lab.write_record` | N/A（回路无该面） | PASS |
| POS-09 | reviewer / internal / — | `decide` | N/A（回路无该面） | PASS |
