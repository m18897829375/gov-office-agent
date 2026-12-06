# D-debug3 待正式回归记录

D-debug3 是 D-debug2 的独立后继，沿用 D-debug 的版本去重与 C-entry/D-entry 的真实启动代理修复。本次仅修改 scenarios/s2_handoff.py 的否定语句解释。源码、各版独立差异及测试输入的哈希见 qa/D-debug3/source-seal.json、changes.json、changes.diff、historical-assets.json。两个历史 raw.jsonl 的原始 SHA-256 和只读来源均已登记。正式 QA 会核验并复制到一次性测试工作目录。业务 Prompt、DSH 配置及模板沿用 D。

冻结的 diag-04 和 diag-19 都授权将登记结果交资料岗，并另写“不要求每周报送进展情况”。D-debug2 将自由名词“进展情况”误认为当前唯一的“登记结果”。D-debug3 从明确的依存位置提取免报物件，保留绑定的周期；明确免报登记结果时仍拦，无法可靠认定附件或受事的语句保留在其语境内。裸“免报”只从紧邻的交付或同文件唯一的交付取指代。不同岗位的对应需同份材料明示全简称，或发文机关、主送、联系人、有效材料共同确定唯一岗位。

轻量实跑结果在 qa/D-debug3/semantic.json。主要检验包括两份冻结材料各七个断言、岗位简称和正负交办11例、三个文种的14个检查、E231五份原稿、今日 field-34 原稿及八份历史正负控制。否定绑定仅对明确表达和可区分物件作机械判断。跨文档指代、多重省略、间接转述、没有证据的岗位全简称，以及资料接收以外的新义务仍要人工复核。文中出现宽泛报送用语时可能收到保守提示，语义检查通过也不自动签发。

D-debug2 的 Edge 自然表单证据、同键重试与 24 次原写请求诊断在 qa/D-debug2-natural-probe.json。D-debug3 仅完成上述独立轻量语义验证，入口和正式全量验证等待场务切窗。真实模型的重试次数、工具调用量和耗时必须以真实场务记录核证。后续运行程序为 probe_release.py 与 formal_release.py。建议的 ≤5 个真实冒烟沿用已冻结 field-34、diag-04、diag-02、field-13、diag-06；优先前三个。证据路径与题集校验在 qa/D-debug3/smoke-inputs.json。
