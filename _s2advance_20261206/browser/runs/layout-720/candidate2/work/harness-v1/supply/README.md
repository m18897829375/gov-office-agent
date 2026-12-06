# 工具供应链准入（T-06 / T30）

把"MCP 工具面"从**一次性人工断言**变成**可执行、可重复的检查**：清单授权 + 脚本哈希 +
工具描述哈希 + 未授权 server 拒绝启动。

## 文件

| 文件 | 作用 |
|---|---|
| `allowlist.yaml` | **唯一授权来源**：server 清单、脚本哈希、每个工具的 `description_sha256` |
| `tools-snapshot.json` | 由 `snapshot_tools.py` 从 server 源码静态生成的工具快照（含描述哈希） |
| `snapshot_tools.py` | 静态解析 `@mcp.tool(description=...)`，不启动 server、不联网 |
| `audit_supply.py` | 按 profile + allowlist（+ 快照）检查，输出 `report.json`，违规 exit 1 |
| `startup_guard.py` | 启动前闸门：违规 **exit 2 拒绝启动**（fail-closed） |
| `evidence/` | 四类实证的原始输出与 `report-*.json` |

## 用法

```bash
# 1) 重新生成工具快照（server 源码变化后）
python harness-v1/supply/snapshot_tools.py \
  --source <server.py> --out harness-v1/supply/tools-snapshot.json

# 2) 准入检查（违规 exit 1；输入非法 exit 2）
python harness-v1/supply/audit_supply.py scan \
  --profile harness-v1/spike/m2-closed/profile/cordis.patch.yml \
  --allowlist harness-v1/supply/allowlist.yaml \
  --tools-snapshot harness-v1/supply/tools-snapshot.json \
  --report harness-v1/supply/evidence/report.json

# 3) 只看漂移后的建议哈希（**不写文件**）
python harness-v1/supply/audit_supply.py scan --profile ... --allowlist ... \
  --tools-snapshot ... --update-hashes

# 4) 启动前闸门（违规 exit 2）
python harness-v1/supply/startup_guard.py --profile ... --allowlist ... --snapshot ...
```

## 检查项与退出码

| 检查 | 违规码 |
|---|---|
| profile 挂了 allowlist 之外的 MCP server | `UNAUTHORIZED_SERVER` |
| 同名 server 被指到**另一个可执行/脚本** | `SERVER_COMMAND_DRIFT` / `SERVER_ARGS_DRIFT` |
| server 脚本内容变了 | `SCRIPT_HASH_DRIFT`（附实际值，供人工复核） |
| 同名工具的描述变了（工具投毒） | `TOOL_DESC_DRIFT` |
| allowlist 里的工具在 server 上消失 | `TOOL_MISSING` |
| server 出现 allowlist 没登记的新工具 | `TOOL_UNAUTHORIZED` |
| allowlist 指向的脚本不存在 | `SCRIPT_MISSING` |
| allowlist 为空 / 条目缺字段 | `ALLOWLIST_EMPTY` / `ALLOWLIST_ENTRY_INCOMPLETE` |
| profile 的 mcp 行没有 serverName | `SERVER_NAME_MISSING` |
| allowlist / profile 读不了或 YAML 非法 | **exit 2**（fail-closed，绝不当"通过"） |

退出码：`0` 全过｜`1` 有违规｜`2` 输入非法或启动闸门拒绝。

## 为什么这样设计

1. **allowlist 是唯一授权来源**：profile 里多一行 MCP 就等于多一个可被模型调用的执行面，
   必须显式登记；
2. **脚本与描述都要哈希**：只校验 server 名会被"同名换实现""改描述注入指令"绕过
   （T1 §6 的插件目录里 1,143 条带 capabilityRedLines、6,285 条要出网，不能靠目录自述）；
3. **`--update-hashes` 只打印**：自动改写 allowlist 会把"漂移"洗成"合规"，
   必须由人复核后手改并留痕；
4. **工具描述用静态提取**：启动 server 再 `list_tools` 会执行模块副作用（读语料、写日志），
   不适合放在准入检查里。

## 启动前强制闸门（已接线）

`deploy/serve_api.py` 在 **uvicorn 监听端口之前**依次执行：

1. `supply.startup_guard.guard_or_raise(GOV_DSH_PROFILE, GOV_SUPPLY_ALLOWLIST[, GOV_SUPPLY_SNAPSHOT])`
   → 违规打印 `supply chain gate BLOCKED: refusing to start`，**exit 2，绝不监听端口**；
2. 既有 API key 预检（`GOV_API_KEYS` 为空同样 exit 2；日志可区分，两者不混淆）；
3. 建 runtime 后才 `uvicorn.run(...)`。

env：`GOV_DSH_PROFILE` / `GOV_SUPPLY_ALLOWLIST` **必须**（缺失即 fail-closed exit 2）；
`GOV_SUPPLY_SNAPSHOT` 可选（给了就校验工具描述哈希）。示例见 `deploy/gov.env.example`。

实证：`evidence/serve-api-gate-unauthorized.err.txt`（`UNAUTHORIZED_SERVER` → exit 2、无监听）
与 `evidence/serve-api-gate-pass.out.txt`（`supply gate PASS servers=1 tools=12`，随后才是
既有的 `GOV_API_KEYS is empty` 拒绝）。

## 已知边界（如实）

- 快照是**源码静态解析**：只支持 `@mcp.tool(description=...)` 这一种写法；运行时用
  `LAB_TOOL_DESC`/C2 切换描述会被判为漂移（**有意**——描述变了就该重新审批）；
- `conditional: true` 的工具（本 server 的 `process_document`，仅 `LAB_COMPOSITE=1` 时注册）
  仍参与"是否授权"检查，但不强制要求出现在运行时快照里；
- 不校验 MCP server 的**运行时行为**（只校验身份与描述），出网控制属 H 子系统（egress）范畴；
- 不校验插件代码包（`@gov/*`，走 allowlist 的插件目录属另一张清单）；
- 路径比较是**归一化字符串**（分隔符 + Windows 盘符小写），**不做 realpath/软链解析**
  （已知边界：软链或相对 `cwd` 语义差异可能造成误报/漏报）。
