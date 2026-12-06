# 交付验收结果（2026-11-30 交付）

- 生成时间：2026-12-01T17:44:18+0800
- 用时：0.1s
- 主机：LAPTOP-4PQL7VO6；Python：3.11.8
- 项目根：`C:\Users\ASUS\Desktop\agent开发项目`
- 结论：**达标（无 FAIL）** — PASS 2 / FAIL 0 / SKIP 0（共 2 项，含工具自检 X.0）

## 只读自检（工具本身是否改了被测树）

- 监控关键文件 10 个：运行前后内容变化 0 个、丢失 0 个。
- 变化清单：无；丢失清单：无。
- 需要写盘的检查（ACL/拒答/G4/G8 演练）均已「快照→运行→逐字节还原」，还原数见各项 `readonly_guard`。

## 汇总表

| ID | 判定 | 检查项 | 耗时 | 命令 / 证据 |
|---|---|---|---|---|
| X.0 | **PASS** | 工具自检：本次运行未改动被监控的交付文件 | 0.0s | `—` |
| W2.3 | **PASS** | DSH 闭环双目录：engine=dsh、mock=false、pass、5/5；两轮自研双链（audit/review_audit）非空，a2-dsh 另有 exec/approval 插件审计 | 0.0s | `—` |

## FAIL 明细（先看这里）

无。

## 全部检查明细

### X.0 · PASS · 工具自检：本次运行未改动被监控的交付文件

- 期望来源：只读硬约束
- 实测：监控 10 个关键文件；变化 0 个、丢失 0 个。
- 命令：`（未执行外部命令）`
- 证据：`上线前五项关键工作-执行报告.md`；`compliance-v1/startup-package-20261130/tracker.csv`；`compliance-v1/startup-package-20261130/gates/G4-越权测试报告.md`；`compliance-v1/startup-package-20261130/gates/G5-日志合规抽样报告.md`；`compliance-v1/startup-package-20261130/gates/G7-标识与注入防护报告.md`

### W2.3 · PASS · DSH 闭环双目录：engine=dsh、mock=false、pass、5/5；两轮自研双链（audit/review_audit）非空，a2-dsh 另有 exec/approval 插件审计

- 期望来源：任务书工作二要求「审计双链（DSH 事件 + 自研哈希链）均落」；e199 为 A2 修复前产物只有自研双链，a2 为修复后产物应四件齐全；报告 §11.1 已注明该差异。
- 实测：- e199-dsh: 摘要符合=True，assertions=5 全 ok=True，自研双链={'audit.ndjson': True, 'review_audit.ndjson': True}，插件审计={'exec-audit.ndjson': False, 'approval-audit.ndjson': False}
  - a2-dsh: 摘要符合=True，assertions=5 全 ok=True，自研双链={'audit.ndjson': True, 'review_audit.ndjson': True}，插件审计={'exec-audit.ndjson': True, 'approval-audit.ndjson': True}
  - gpu-accept-03: 摘要符合=True，assertions=5 全 ok=True，自研双链={'audit.ndjson': True, 'review_audit.ndjson': True}，插件审计={'exec-audit.ndjson': True, 'approval-audit.ndjson': True}
  说明：e199-dsh 只有自研双链（audit/review_audit），插件审计 exec/approval 在 a2-dsh 才出现——这与报告 §11.1「A2 修复相对 run_dir 导致的 ENOENT」一致，已作为已知差异披露。
  说明：gpu-accept-03 是 2026-12-01 GPU 现场复验轮（S2 修订轮提示词修复后的 5/5），见 验收/DSH-GPU-ACCEPTANCE.md。
- 命令：`（未执行外部命令）`
- 证据：`harness-v1/runs/e2e/e199-dsh/e199-dsh-01/summary.json`；`harness-v1/runs/e2e/a2-dsh/a2-dsh-01/summary.json`；`harness-v1/runs/e2e/e199-dsh/e199-dsh-01`；`harness-v1/runs/e2e/a2-dsh/a2-dsh-01`
- 结构化实测：`{"runs": [{"run": "e199-dsh", "fields_ok": true, "assertions": 5, "all_ok": true, "audits": {"audit.ndjson": true, "review_audit.ndjson": true}, "plugin": {"exec-audit.ndjson": false, "approval-audit.ndjson": false}}, {"run": "a2-dsh", "fields_ok": true, "assertions": 5, "all_ok": true, "audits": {"audit.ndjson": true, "review_audit.ndjson": true}, "plugin": {"exec-audit.ndjson": true, "approval-audit.ndjson": true}}, {"run": "gpu-accept-03", "fields_ok": true, "assertions": 5, "all_ok": true, "audits": {"audit.ndjson": true, "review_audit.ndjson": true}, "plugin": {"exec-audit.ndjson": true, "approval-audit.ndjson": true}}], "problems": []}`

## 怎么读这份结果

- **PASS**：本次在本机重跑/重算，实测满足期望，且证据文件存在。
- **FAIL**：实测不满足期望。先点开该条「证据」，再看「期望来源」对应的报告原句；若报告说 X、实测 Y，说明交付文档与产物不一致。
- **SKIP**：本机无法判定（需 GPU/远端/人工签字），不给出结论，也不拿报告顶替实测。
- 本工具不能证明：真实用户可用性、合规书面意见、生产安全。它是**复算工具**，不是上线门禁。
