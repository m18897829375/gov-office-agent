# _wp11_sso —— P1-02（SSO / OIDC + 公文会议样板）工作包

> 项目非 git；本目录保存**原始文件备份、diff、原始输出与离线证据**，便于复核与回退。

## 1. 目录

| 路径 | 内容 |
|---|---|
| `backup/` | 改动前原文件（`*.20261130-230435.bak`），可用于逐字节回退 |
| `changes.diff` | 既有文件的 unified diff（10 个文件，含 README/env 示例） |
| `manifest.json` | 每个改动文件的 before/after sha256 与行数 |
| `logs/pytest-p1-sso-integration.txt` | 12 条集成测试原始输出（-v） |
| `logs/pytest-full-final.txt` | 全量 pytest 原始输出（收尾时生成） |
| `logs/oidc-offline-login.txt` | 离线登录/矩阵/审计/跨租户摘要（人读） |
| `evidence/oidc-offline-login.json` | 同一证据的结构化版本（**令牌已脱敏**） |
| `evidence/runtime/` | 证据运行目录（audit/trajectory/api.db 等，已扫描无令牌） |
| `evidence/pilot-policy.yaml` | 证据使用的试点策略（default 策略之外的对照） |
| `run_evidence.py` | 重新生成离线证据（mock IdP + TestClient，不启端口/不连外网） |
| `mkdiff.py` | 重新生成 `changes.diff` / `manifest.json` |

## 2. 改动清单

**修改（有 diff/备份）**

- `api/auth.py`：OIDC 模式文档与注释（行为分支在 `authz/identity.py::build_provider`）
- `api/app.py`：`create_app(..., oidc_config=...)`；202 决策审计补 `tenant_id/args_digest/subject`；`_require_task` 跨租户 → 404
- `authz/identity.py`：`build_provider(mode="oidc")` 接真实 Provider；`OIDCProvider` 惰性导出（保留 import 路径）
- `src/gov_harness/gateway.py`：`decision.made`（含 deny 路径）补 `tenant_id/args_digest/subject`
- `scripts/web_server.py`：`print_startup_identity()`（启动身份提示只写 stdout）；OIDC 模式不再打印静态开发 key
- `tests/test_authz_identity.py`、`tests/test_api_auth_mode.py`：把已过时的「OIDC 未实现」断言改为「缺配置在启动期失败」（意图不变、更严格）
- `authz/README.md`、`web/README.md`、`deploy/gov.env.example`：OIDC 文档与配置样例

**新增**

- `authz/oidc.py`（Provider）
- `tests/mock_idp.py`（仅测试 mock IdP）
- `tests/test_authz_oidc.py`（27）
- `tests/test_p1_sso_integration.py`（12）
- `tests/test_p1_token_discipline.py`（4）
- `tests/test_gov_system_stub.py`（10）
- `tools/adapters/gov_system_stub.py`（+ `tools/__init__.py`、`tools/adapters/__init__.py`）
- `docs/p1-sso.md`
- `P1-02-REPORT.md`

## 3. 重要约定

- **gateway.py 的审计字段变更**使 `scenarios.e2e.boundary` 的 `src` 快照从
  `sha256:7358865b…` 变为 `sha256:b0972850…`；`tests/test_scenario_pipeline.py` 的常量已由
  p1-gateway 按 old→new 更新（本包不再改 gateway.py）。
- mock IdP 的 RSA 私钥**只在测试进程内存**生成（纯标准库）；测试断言私钥 `d` 未出现在任何运行目录文件中。
- 证据 JSON 不含 access_token/id_token/client_secret（`OIDCTokenSet.to_dict()` 默认脱敏）。

## 4. 复现

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1
python _wp11_sso\run_evidence.py
python _wp11_sso\mkdiff.py
python -m pytest tests/test_authz_oidc.py tests/test_p1_sso_integration.py tests/test_p1_token_discipline.py tests/test_gov_system_stub.py -q
```

