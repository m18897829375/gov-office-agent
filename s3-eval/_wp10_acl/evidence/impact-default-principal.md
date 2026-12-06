# WP10 影响面：默认主体下 ACL 动到了哪些 S1 query

- 生成：2026-11-30 22:01:17+0800
- 主体：`{'role': 'clerk', 'department': 'housing', 'max_clearance': 'internal'}`；ACL：`synthetic_acl.jsonl`（5 条）
- 语料 71 篇，**有 ACL 标注 3 篇（4.2%）**：['qa-001', 'reg-003', 'reg-019']
- 73 条 S1 item 里，预取阶段被 ACL 丢掉文档的：**7 条**

| item | query | 丢弃（doc/规则） | 保留 |
|---|---|---|---|
| s1-real-0015 | 职工医保需要交满多少年？ | reg-019/department_scope, reg-019/department_scope | qa-015 |
| s1-real-0029 | 职业培训补贴如何申领？ | reg-019/department_scope | qa-024, reg-024 |
| s1-real-0030 | 个体经营或灵活就业人员就业登记的范围是什么？ | reg-019/department_scope | qa-025, reg-001 |
| s1-real-0056 | 生育保险可以报销哪些费用？具体怎么保障? | reg-019/department_scope, reg-019/department_scope | reg-014 |
| s1-real-0063 | 企业职工到底多少岁可以退休？ | reg-019/department_scope | qa-006, reg-008 |
| s1-real-0067 | 职工医保个人账户可以给家人使用吗？ | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope | （空） |
| s1-real-0069 | 办理企业职工养老保险退休需要满足什么条件？ | reg-019/department_scope, reg-019/department_scope, reg-019/department_scope | （空） |

## ACL 标注质量

| doc_id | 语料里有 | ACL 标题 | 语料标题 | 标题一致 |
|---|---|---|---|---|
| qa-001 | 是 | 住宅专项维修资金管理办法问答 | 老小区更换电梯能用维修基金吗？ | **否** |
| reg-003 | 是 | 住宅专项维修资金管理办法 | 住宅专项维修资金管理办法 | 是 |
| reg-019 | 是 | 荆州市职工基本医疗保险实施办法 | 荆州市职工基本医疗保险实施办法 | 是 |
| reg-secret-1 | 否（仅合成） | 内部审计工作底稿（合成） | — | **否** |
| reg-sens-1 | 否（仅合成） | 未公开的征收补偿测算方案（合成） | — | **否** |
