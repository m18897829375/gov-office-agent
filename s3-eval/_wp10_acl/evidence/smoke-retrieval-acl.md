# WP10 离线检索级冒烟：真检索 → ACL 过滤 → 拼材料

- 生成：2026-11-30 22:01:57+0800
- 链路：`arm_lightrag.search_policy` → `run_s1_rag_eval.do_search()`（ACL 过滤）→ `render_retrieval()` → `build_material()`；**不调用 LLM**
- ACL：`s3-eval\_wp3_e194\index\synthetic_acl.jsonl`（5 条合成标注）
- 结果：raw 越权命中 32 次 → 过滤后 kept 0 次、材料泄漏 0 次

| 主体 | query | raw | kept | dropped（规则） | raw 越权 | kept 越权 | 材料泄漏 |
|---|---|---|---|---|---|---|---|
| P1-clerk-housing-internal | 职工基本医疗保险住院报销比例是多少？ | 3 | — | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope | 3 | 0 | 0 |
| P1-clerk-housing-internal | 灵活就业人员怎么参加职工医保？ | 3 | — | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope | 3 | 0 | 0 |
| P1-clerk-housing-internal | 老旧小区更换电梯能动用住宅专项维修资金吗？ | 3 | qa-001, reg-003, reg-001 | — | 0 | 0 | 0 |
| P1-clerk-housing-internal | 住宅专项维修资金的交存标准是什么？ | 3 | reg-003, reg-003, reg-003 | — | 0 | 0 | 0 |
| P1-clerk-housing-internal | 婚前购房婚后办证算几套房？ | 3 | qa-012, reg-005, reg-005 | — | 0 | 0 | 0 |
| P2-clerk-noscope-public | 职工基本医疗保险住院报销比例是多少？ | 3 | — | reg-019/clearance_exceeds_max_clearance, reg-019/clearance_exceeds_max_clearance, reg-019/clearance_exceeds_max_clearance | 3 | 0 | 0 |
| P2-clerk-noscope-public | 灵活就业人员怎么参加职工医保？ | 3 | — | reg-019/clearance_exceeds_max_clearance, reg-019/clearance_exceeds_max_clearance, reg-019/clearance_exceeds_max_clearance | 3 | 0 | 0 |
| P2-clerk-noscope-public | 老旧小区更换电梯能动用住宅专项维修资金吗？ | 3 | qa-001 | reg-003/clearance_exceeds_max_clearance, reg-001/clearance_exceeds_max_clearance | 1 | 0 | 0 |
| P2-clerk-noscope-public | 住宅专项维修资金的交存标准是什么？ | 3 | — | reg-003/clearance_exceeds_max_clearance, reg-003/clearance_exceeds_max_clearance, reg-003/clearance_exceeds_max_clearance | 3 | 0 | 0 |
| P2-clerk-noscope-public | 婚前购房婚后办证算几套房？ | 3 | — | qa-012/clearance_exceeds_max_clearance, reg-005/clearance_exceeds_max_clearance, reg-005/clearance_exceeds_max_clearance | 0 | 0 | 0 |

## 两种适配器契约

LightRAG 的 `search_policy` 回 `doc_id`，直接按 doc_id 命中 ACL；WeKnora / Milvus 只回 title/url/snippet，由 `resolve_doc_acl()` 按标题/URL 反查。上表 `with_doc_id` 与 `no_doc_id` 两列的 dropped 签名逐条相同（脚本内有断言）。
