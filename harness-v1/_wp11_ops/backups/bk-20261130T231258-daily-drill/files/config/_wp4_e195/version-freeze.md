# DSH 版本冻结基线（WP4-4）

> 适用范围：生产/验收环境的 **DeepSeek Harness（DSH）宿主版本**，以及与之绑定的
> profile / 插件 / MCP 契约。本文不含 `harness-v1` 自身版本（那是 `install-info.json`
> 里的 `app_version` + `manifest_sha256`，见 WP4-REPORT）。

## 0. 结论先行

| 项 | 冻结值 |
|---|---|
| **生产锁定 DSH 版本** | **`0.2.2-rc.5`**（当前安装版即此版本，已在本仓库多次实测：E121–E126、T4、T38、A3 链） |
| 冻结粒度 | 客户端版本 + `DSH_HOME/profiles/*` 全量 + `@deepseek-ai/dsh-*` 插件版本 + MCP server 脚本哈希 |
| 允许升级的前提 | 本文 §3 的 12 项回归全绿 **且** §4 的回滚点已就位 |
| 当前状态 | **冻结生效中**；本轮（WP4）未升级、未改动 DSH |

版本证据（两处独立来源，指向同一版本号）：

1. `harness-v1/experiments/n-obs/results/A-r1-meta.json` → `"dsh_version": "0.2.2-rc.5"`
2. `harness-v1/**/t38-impl.md` → 「静态取证（安装版 DSH **0.2.2-rc.5**）」
3. `harness-v1/**/d-gating.md` → 「实现取证（T38，DSH **0.2.2-rc.5** 安装版源码）」

> 为什么必须冻结：`harness-v1` 不是独立进程，它**寄生在 DSH 的插件/审批/MCP 契约上**
> （profile patch → 插件装载 → 工具描述 → 审批事件 → 会话 JSONL）。
> DSH 升级会同时移动这 5 个接触面，任何一处变化都会让供应链闸门、审批策略、
> 轨迹取证静默失效——这类失效**不会报错**，只会让证据变假。

## 1. 被冻结的 5 个接触面（升级时逐项检查）

| # | 接触面 | harness-v1 侧依赖 | 破坏后果 |
|---|---|---|---|
| 1 | **profile patch schema**（`cordis.patch.yml` 的 `insert/name/config`） | `spike/m2-closed`、`dsh/profile`、`experiments/*/dsh-home` | 插件装不上 → 服务起不来或工具缺失 |
| 2 | **MCP client 配置形状**（`@deepseek-ai/dsh-mcp-client` 的 `serverName/transport/command/args/cwd`） | `supply/audit_supply.py:iter_mcp_rows` | 供应链闸门解析不到 server → 误判"未授权"或漏判 |
| 3 | **工具清单与描述文本** | `supply/allowlist.yaml` 的 `description_sha256`、`supply/tools-snapshot.json` | 描述漂移 → 闸门 fail-closed 拒绝启动（或哈希对不上） |
| 4 | **审批事件/策略**（`--permission-mode`、`--approval-policy`、approval request/decide 形状） | `api/app.py` 的 `/v1/approvals*`、`deploy/systemd/*`、`gov-pre-execute` 插件 | 审批链断裂：该拦的不拦，或全部卡死 |
| 5 | **会话/轨迹 JSONL**（events 结构） | `obs/trace_tree.py`、`eval/*`、审计导出 | 轨迹取证与评测口径失真 |

## 2. 冻结操作（每次交付前执行，5 分钟）

```powershell
# 1) 记版本
& "C:\Users\ASUS\AppData\Local\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.cmd" --version
# 期望：0.2.2-rc.5

# 2) 记 profile 指纹（DSH_HOME 下所有 patch 文件）
Get-ChildItem -Recurse -Filter *.yml "$env:USERPROFILE\.dsh\profiles" |
  Get-FileHash -Algorithm SHA256 | Format-Table Path,Hash

# 3) 记工具描述快照（MCP 侧）
python harness-v1\supply\snapshot_tools.py --profile <生产profile> --out harness-v1\supply\tools-snapshot.json

# 4) 闸门自检（必须通过；不通过就别发布）
python harness-v1\supply\startup_guard.py --profile <生产profile> --allowlist harness-v1\supply\allowlist.yaml --snapshot harness-v1\supply\tools-snapshot.json
```

产出物归档到 `_wp4_e195/freeze/<日期>/`：`dsh-version.txt`、`profile-hashes.txt`、
`tools-snapshot.json`、`guard-report.json`。

## 3. 升级回归 checklist（12 项，全绿才允许升）

> 在**隔离 DSH_HOME** 上做（`$env:DSH_HOME = <新目录>`），不碰生产 profile。

| # | 检查 | 通过判据 | 失败处置 |
|---|---|---|---|
| 1 | `dsh --version` | 等于候选版本 | 记录实际值，回到候选评审 |
| 2 | profile 装载 | `dsh --profile <p> --json` 能起会话，无 `plugin not found` | 修 patch 或回滚 |
| 3 | MCP 握手 | `tools/list` 返回的 tool 名集合 == 旧快照集合 | 更新 allowlist（需人工复核 + 记录 diff） |
| 4 | 工具描述哈希 | `startup_guard.py` PASS，`TOOL_DESC_DRIFT`=0 | 同上；**禁止**直接 `--update-hashes` 改文件 |
| 5 | 供应链闸门 | `serve_api.py` 启动日志 `supply gate PASS servers=N tools=M` 且 N/M 与旧版一致 | 回滚 |
| 6 | 审批：ask 模式 | 触发一次需审批的工具调用，出现 approval request 并能 decide | 回滚（审批链是红线和合规要件） |
| 7 | 审批：越权拒绝 | `read-only` + 写工具 → 拒绝且给出可读理由 | 回滚 |
| 8 | 会话事件格式 | 新 events.jsonl 能被 `obs/trace_tree.py` 解析，字段不缺 | 回滚或适配解析器（要先改代码再升级） |
| 9 | 22 步 A3 链 | 22/22 步、`finish(complete)`、0 错误 | 回滚 |
| 10 | 回归门禁 | `pytest harness-v1/tests -q` 全绿（node 用例另行） | 回滚 |
| 11 | 策略门禁 | `eval/gate.py --suite regression` N/N | 回滚 |
| 12 | 离线包自检 | 新机 `install.sh --verify` → `verify-report.json.passed=true` | 回滚 |

## 4. 回滚点（每个都必须提前准备好）

| 回滚点 | 内容 | 恢复动作 | 目标耗时 |
|---|---|---|---|
| R1 | 旧版 DSH 安装包（`0.2.2-rc.5` 安装器/离线安装目录） | 卸载新版 → 装回旧版 → 校验 `--version` | ≤15 min |
| R2 | 冻结的 `DSH_HOME` 快照（profiles + storages） | 覆盖回 `DSH_HOME` | ≤5 min |
| R3 | `supply/allowlist.yaml` + `tools-snapshot.json`（git 外备份，带 sha256） | 覆盖回仓库 → 重跑闸门 | ≤5 min |
| R4 | 服务侧 `harness-v1`：`install.sh --rollback`（`/opt/gov/backup/app` + `install-info.prev.json`） | `install.sh --target /opt/gov --rollback` → 重启 gov-api | ≤5 min |
| R5 | `gov.env`（含 `GOV_API_KEYS`、`GOV_DSH_PROFILE`、`GOV_SUPPLY_*`） | 覆盖回 `/etc/gov/gov.env` → `systemctl restart gov-api` | ≤2 min |

回滚后的**必验三条**：`/v1/healthz` 200、`supply gate PASS`、`install-info.json` 版本回到上一版。

## 5. 纪律

- **不允许**"顺手升级"：任何 DSH 版本变化都必须走 §3 全表 + §4 回滚点。
- **不允许**在生产 profile 上试新版本；隔离 `DSH_HOME` 是硬要求。
- 升级期间 **Pacer 耐久跑不得重启**（会毁掉 soak 时序证据）；升级窗口要与耐久跑错开。
- 版本号、profile 哈希、闸门报告三者一起归档；只记版本号不算冻结。
