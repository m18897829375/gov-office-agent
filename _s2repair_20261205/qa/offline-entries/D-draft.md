### E{ID}：依据待补与送审分流（离线，2026-12-05）

父快照 C af1897203af04e264b61e8c37ad1836573e9d70a4f7374366a06342b115a4b65；候选 D dac35d623a5f3af0bd899b522e34468ca6adba2ac556788e127358b0fde6ab02.
通知、请示和报告分别核验可编辑、已知缺依据、引用无据以及同版本人审门。支持有据修订与人工/DSH同版送审；新修订不覆盖历史稿。

封存清单 681 项，Python {'pass': 1073, 'failure': 8, 'error': 0, 'skipped': 0}，Node {'tests': 104, 'pass': 104, 'fail': 0, 'skipped': 0}，相对冻结A新增失败 []。
剩余失败逐条记录：tests.test_api_scenarios::test_reject_revise_approve_finalize_and_evidence、tests.test_b3_messages_materials::test_messages_with_invalid_revision_keeps_draft_and_returns_reason、tests.test_business_mcp::test_submit_requires_validation_ok、tests.test_business_mcp::test_legacy_submit_without_body_keeps_old_path、tests.test_dsh_generator::test_committed_revise_skips_second_write、tests.test_dsh_generator::test_revise_with_instruction_records_meta_evidence、tests.test_scenario_pipeline::test_mock_e2e_passes_and_writes_evidence、tests.test_web_contract::test_ui_mock_flow_end_to_end。
新增离线24组合：通知/请示/报告各自验证八项（可核条款、明确转引、无据待补、否定、废止、体例、新增巡查、保留否定），24/24符合断言。聚焦依据与重试13/13通过；本地真实Edge和本地HTTP业务写工具/网关、SQLite/文件复验C异常回显及原请求重试，推理使用注入。8组历史同字节输入与r1原文以assemble=False回放：C有6/8过程序门，D为3/8。3个从通过转为拦截的固定反例为E225 complete-03遗漏指定展示动作、blind-11新增包裹材质、blind-12新增督促巡查；其余5组判定相同。该样本为保留的历史稿，不是模型新生首过率。

复核根 C:/Users/ASUS/Desktop/agent开发项目/_s2repair_20261205。版本测试 python qa_versions.py run D <新目录名>；专题证据 python qa/D-prep/replay_cases.py C 或 D；qa/D-independent-check-180038/check_grounding.py、check_c.py、targeted.txt、history-C.json 和 history-D.json。
共享工作区在A冻结后有并行变化，见qa/concurrent-source-observation.json；本条只比较冻结父子快照，不把其他会话变化并入结果。未使用GPU，本条不报告生产延迟或人工签发率。
D 有意替换了一项旧的报告装配期望，原测试期望与三文种逐条核验新契约冲突。对共享源码并行变化的合入预演发现3处文本冲突、1处语义需复核；本次只交付隔离候选D，共享工作副本未被替换。
