### E{ID}：网关日志并发一致性（离线，2026-12-05）

父快照 A d407eb5143ba2e8bb58f792c0b9546e130a0aa2cccfe5042c716a69b8f89bc1a；候选 B ec77dabc8ad9780a8579bbe35f3c62522f218986bd002dad8035f30ae1151286.
SQLite分配日志次序、网关写入及日志文件对账。独立线程/进程分别5、20并发；核对相同ID下的任务、步骤、阶段与摘要，不把行数相等作为通过。

封存清单 678 项，Python {'pass': 1060, 'failure': 8, 'error': 0, 'skipped': 0}，Node {'tests': 104, 'pass': 104, 'fail': 0, 'skipped': 0}，相对冻结A新增失败 []。
剩余失败逐条记录：tests.test_api_scenarios::test_reject_revise_approve_finalize_and_evidence、tests.test_b3_messages_materials::test_messages_with_invalid_revision_keeps_draft_and_returns_reason、tests.test_business_mcp::test_submit_requires_validation_ok、tests.test_business_mcp::test_legacy_submit_without_body_keeps_old_path、tests.test_dsh_generator::test_committed_revise_skips_second_write、tests.test_dsh_generator::test_revise_with_instruction_records_meta_evidence、tests.test_scenario_pipeline::test_mock_e2e_passes_and_writes_evidence、tests.test_web_contract::test_ui_mock_flow_end_to_end。
独立结果：thread 5 路，完成5，文件/库10/10行，错位0，重复0；thread 20 路，完成20，文件/库40/40行，错位0，重复0；process 5 路，完成5，文件/库10/10行，错位0，重复0；process 20 路，完成20，文件/库40/40行，错位0，重复0。

复核根 C:/Users/ASUS/Desktop/agent开发项目/_s2repair_20261205。版本测试 python qa_versions.py run B <新目录名>；专题证据 qa/B/journal-public/results.json；python qa_journal.py B <新目录名>。
共享工作区在A冻结后有并行变化，见qa/concurrent-source-observation.json；本条只比较冻结父子快照，不把其他会话变化并入结果。未使用GPU，本条不报告生产延迟或人工签发率。
同工况 A 版：5线程5/5任务异常，20线程20/20异常，5进程4/5异常，20进程19/20异常。四组的日志文件与数据库逐行均不相符。
