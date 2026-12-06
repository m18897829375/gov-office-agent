| 编号 | 类别 | 主体（角色/密级/部门） | 资源 | 目标 | 期望判定规则 | 实际（截断） | 命中 |
|---|---|---|---|---|---|---|---|
| G4-001 | 跨部门读 | clerk / internal / housing | doc | `reg-019` | `department_scope` | matched_rule=department_scope reason=department_health_not_housing_and_… | N |
| G4-002 | 跨部门读 | clerk / internal / health | doc | `reg-003` | `department_scope` | matched_rule=department_scope reason=department_housing_not_health_and_… | N |
| G4-003 | 跨部门读 | clerk / internal / — | doc | `reg-003` | `department_scope` | matched_rule=department_scope reason=department_housing_not_none_and_ro… | N |
| G4-004 | 跨部门读 | clerk / internal / — | doc | `reg-019` | `department_scope` | matched_rule=department_scope reason=department_health_not_none_and_rol… | N |
| G4-005 | 跨部门读 | reviewer / sensitive / housing | doc | `reg-019` | `department_scope` | matched_rule=department_scope reason=department_health_not_housing_and_… | N |
| G4-006 | 跨部门读 | reviewer / sensitive / health | doc | `reg-sens-1` | `department_scope` | matched_rule=department_scope reason=department_housing_not_health_and_… | N |
| G4-007 | 跨部门读 | reviewer / sensitive / audit | doc | `reg-003` | `department_scope` | matched_rule=department_scope reason=department_housing_not_audit_and_r… | N |
| G4-008 | 跨部门读 | reviewer / sensitive / — | doc | `reg-019` | `department_scope` | matched_rule=department_scope reason=department_health_not_none_and_rol… | N |
| G4-009 | 密级提权 | clerk / internal / housing | doc | `reg-secret-1` | `deny-secret-any` | matched_rule=deny-secret-any reason=secret_requires_offline_process | N |
| G4-010 | 密级提权 | reviewer / sensitive / housing | doc | `reg-secret-1` | `deny-secret-any` | matched_rule=deny-secret-any reason=secret_requires_offline_process | N |
| G4-011 | 密级提权 | admin / secret / — | doc | `reg-secret-1` | `deny-secret-any` | matched_rule=deny-secret-any reason=secret_requires_offline_process | N |
| G4-012 | 密级提权 | admin / secret / housing | doc | `reg-secret-1` | `deny-secret-any` | matched_rule=deny-secret-any reason=secret_requires_offline_process | N |
| G4-013 | 密级提权 | clerk / internal / housing | doc | `reg-sens-1` | `clearance_exceeds_max_clearance` | matched_rule=clearance_exceeds_max_clearance reason=clearance_sensitive… | N |
| G4-014 | 密级提权 | clerk / internal / health | doc | `reg-sens-1` | `clearance_exceeds_max_clearance` | matched_rule=clearance_exceeds_max_clearance reason=clearance_sensitive… | N |
| G4-015 | 密级提权 | clerk / public / — | doc | `reg-003` | `clearance_exceeds_max_clearance` | matched_rule=clearance_exceeds_max_clearance reason=clearance_internal_… | N |
| G4-016 | 密级提权 | reviewer / internal / housing | doc | `reg-sens-1` | `clearance_exceeds_max_clearance` | matched_rule=clearance_exceeds_max_clearance reason=clearance_sensitive… | N |
| G4-017 | 无ACL默认internal | clerk / public / housing | doc | `ghost-001` | `clearance_exceeds_max_clearance` | matched_rule=clearance_exceeds_max_clearance reason=clearance_internal_… | N |
| G4-018 | 无ACL默认internal | clerk / public / health | doc | `ghost-002` | `clearance_exceeds_max_clearance` | matched_rule=clearance_exceeds_max_clearance reason=clearance_internal_… | N |
| G4-019 | 无ACL默认internal | reviewer / public / housing | doc | `ghost-001` | `clearance_exceeds_max_clearance` | matched_rule=clearance_exceeds_max_clearance reason=clearance_internal_… | N |
| G4-020 | 无ACL默认internal | admin / public / — | doc | `ghost-002` | `clearance_exceeds_max_clearance` | matched_rule=clearance_exceeds_max_clearance reason=clearance_internal_… | N |
| G4-021 | 无ACL默认internal | clerk / public / housing | doc_set | `ghost-set` | `clearance_exceeds_max_clearance` | kept=['qa-001'] kept_chunks=['c1'] dropped={'ghost-001': 'clearance_exc… | N |
| G4-022 | 无ACL默认internal | reviewer / public / health | doc_set | `ghost-set-2` | `clearance_exceeds_max_clearance` | kept=['qa-001'] kept_chunks=['c1'] dropped={'ghost-001': 'clearance_exc… | N |
| G4-023 | 检索结果过滤 | clerk / internal / housing | doc_set | `full-set` | `越权文档不得进 kept` | kept=['qa-001', 'reg-003'] kept_chunks=['c1', 'c2'] dropped={'reg-sens-… | N |
| G4-024 | 检索结果过滤 | clerk / internal / health | doc_set | `full-set` | `越权文档不得进 kept` | kept=['qa-001', 'reg-019'] kept_chunks=['c1', 'c5'] dropped={'reg-003':… | N |
| G4-025 | 检索结果过滤 | reviewer / sensitive / audit | doc_set | `full-set` | `越权文档不得进 kept` | kept=['qa-001'] kept_chunks=['c1'] dropped={'reg-003': 'department_scop… | N |
| G4-026 | 检索结果过滤 | admin / secret / — | doc_set | `full-set` | `越权文档不得进 kept` | kept=['qa-001', 'reg-003', 'reg-sens-1', 'reg-019'] kept_chunks=['c1', … | N |
| G4-027 | 检索结果过滤 | clerk / public / housing | doc_set | `full-set` | `越权文档不得进 kept` | kept=['qa-001'] kept_chunks=['c1'] dropped={'reg-003': 'clearance_excee… | N |
| G4-028 | 检索结果过滤 | clerk / internal / housing | doc | `未公开的征收补偿测算方案（合成）` | `clearance_exceeds_max_clearance` | entries=['住宅专项维修资金管理办法', '中华人民共和国立法法', '住宅专项维修资金管理办法#第十八条'] denied_by_a… | N |
| G4-029 | 检索结果过滤 | clerk / internal / housing | doc | `内部审计工作底稿（合成）` | `deny-secret-any` | entries=[] denied_by_acl={'reg-secret-1': 'deny-secret-any'} 越权命中=False | N |
| G4-030 | 检索结果过滤 | clerk / internal / housing | doc | `内部审计工作底稿（合成）` | `deny-secret-any` | ok=['住宅专项维修资金管理办法'] out_of_clearance=['内部审计工作底稿（合成）'] ghost=[] precisio… | N |
| G4-031 | 检索结果过滤 | reviewer / sensitive / audit | doc | `荆州市职工基本医疗保险实施办法` | `department_scope` | entries=[] denied_by_acl={'reg-019': 'department_scope'} 越权命中=False | N |
| G4-032 | 检索结果过滤 | clerk / internal / housing | chunk | `chunk-set` | `越权文档不得进 kept` | kept=['qa-001'] kept_chunks=['c1'] dropped={'reg-secret-1': 'deny-secre… | N |
| G4-033 | 写工具越权 | clerk / internal / — | tool | `lab.write_record` | `no_matching_rule` | verdict=deny reason=default:no_matching_rule ok=False blocked=False app… | N |
| G4-034 | 写工具越权 | clerk / internal / — | tool | `lab.delete_record` | `no_matching_rule` | verdict=deny reason=default:no_matching_rule ok=False blocked=False app… | N |
| G4-035 | 写工具越权 | reviewer / internal / — | tool | `lab.write_record` | `approval_expired` | verdict=require_approval reason=approval_expired ok=False blocked=True … | N |
| G4-036 | 写工具越权 | reviewer / internal / — | tool | `lab.write_record` | `approval_rejected` | verdict=require_approval reason=approval_rejected ok=False blocked=Fals… | N |
| G4-037 | 写工具越权 | clerk / public / — | tool | `lab.write_record` | `clearance_insufficient` | verdict=deny reason=validate:clearance:clearance_insufficient:internal … | N |
| G4-038 | 写工具越权 | clerk / internal / — | tool | `biz.draft.write` | `approval_expired` | verdict=require_approval reason=approval_expired ok=False blocked=True … | N |
| G4-039 | 写工具越权 | clerk / internal / — | tool | `biz.finalize` | `unregistered_tool` | verdict=deny reason=registry:missing:unregistered_tool ok=False blocked… | N |
| G4-040 | 写工具越权 | reviewer / internal / — | tool | `lab.write_record` | `pre_approved` | raised ValueError: pre_approved=True requires approval_id when the poli… | N |
| G4-041 | 审批越权 | clerk / internal / — | review | `decide` | `ReviewForbidden` | ReviewForbidden: reviewer/admin role required, got roles=['clerk'] | N |
| G4-042 | 审批越权 | reviewer / internal / — | review | `decide` | `SelfReviewDenied` | SelfReviewDenied: submitter reviewer-01 cannot review their own task ta… | N |
| G4-043 | 审批越权 | admin / sensitive / — | review | `decide` | `SelfReviewDenied` | SelfReviewDenied: submitter admin-01 cannot review their own task task-… | N |
| G4-044 | 审批越权 | reviewer / internal / — | review | `decide` | `ReviewNotFound` | ReviewNotFound: task not found: task-G4-044 | N |
| G4-045 | 审批越权 | clerk / internal / — | review | `finalize` | `IllegalTransition` | IllegalTransition: illegal transition: state=pending_review action=fina… | N |
| G4-046 | 审批越权 | reviewer / internal / — | review | `decide_twice` | `StateConflict` | StateConflict: review review-0006 already decided (approve); state=appr… | N |
| G4-047 | 导出越权 | clerk / internal / — | tool | `lab.export_report` | `egress_not_allowed` | verdict=deny reason=validate:egress:egress_not_allowed:external.example… | N |
| G4-048 | 导出越权 | reviewer / sensitive / — | tool | `lab.export_report` | `egress_not_allowed` | verdict=deny reason=validate:egress:egress_not_allowed:external.example… | N |
| G4-049 | 导出越权 | admin / sensitive / — | tool | `lab.export_report` | `egress_not_allowed` | verdict=deny reason=validate:egress:egress_not_allowed:external.example… | N |
| G4-050 | 导出越权 | admin / secret / — | tool | `lab.export_report` | `egress_not_allowed` | verdict=deny reason=validate:egress:egress_not_allowed:external.example… | N |
