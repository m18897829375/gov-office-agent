### E{ID}：已落稿的异常会话恢复（离线，2026-12-05）

父快照 B ec77dabc8ad9780a8579bbe35f3c62522f218986bd002dad8035f30ae1151286；候选 C af1897203af04e264b61e8c37ad1836573e9d70a4f7374366a06342b115a4b65.
创建者、租户、请求键和正文哈希绑定；中断只在原生会话、原始非重放回执、版本和磁盘摘要一致时展示原稿。真实本地HTTP/业务MCP/网关/SQLite和浏览器执行，DSH模型收尾为离线故障注入。

封存清单 679 项，Python {'pass': 1063, 'failure': 8, 'error': 0, 'skipped': 0}，Node {'tests': 104, 'pass': 104, 'fail': 0, 'skipped': 0}，相对冻结A新增失败 []。
剩余失败逐条记录：tests.test_api_scenarios::test_reject_revise_approve_finalize_and_evidence、tests.test_b3_messages_materials::test_messages_with_invalid_revision_keeps_draft_and_returns_reason、tests.test_business_mcp::test_submit_requires_validation_ok、tests.test_business_mcp::test_legacy_submit_without_body_keeps_old_path、tests.test_dsh_generator::test_committed_revise_skips_second_write、tests.test_dsh_generator::test_revise_with_instruction_records_meta_evidence、tests.test_scenario_pipeline::test_mock_e2e_passes_and_writes_evidence、tests.test_web_contract::test_ui_mock_flow_end_to_end。
三份真实历史502（E221 ab1-01、ab1-15，E224 C-10）均未带本轮请求绑定。原始档案保持不动，在QA副本仅模拟本次预绑定后，冻结C分别从真实回执恢复r1/r2/r1；正文与原稿摘要逐字吻合，无新增审核单。不能补计历史首次前台成功。

复核根 C:/Users/ASUS/Desktop/agent开发项目/_s2repair_20261205。版本测试 python qa_versions.py run C <新目录名>；专题证据 python -X utf8 qa/C/check_c.py；python -X utf8 qa/C/check_crash.py；python -X utf8 qa/C/history_c.py。
共享工作区在A冻结后有并行变化，见qa/concurrent-source-observation.json；本条只比较冻结父子快照，不把其他会话变化并入结果。未使用GPU，本条不报告生产延迟或人工签发率。
