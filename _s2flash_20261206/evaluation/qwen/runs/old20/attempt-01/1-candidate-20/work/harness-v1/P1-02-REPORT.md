# P1-02 报告：SSO / OA 身份集成（可插拔 OIDC + 公文/会议样板）

- 执行日期：2026-11-30
- 工作目录：`C:\Users\ASUS\Desktop\agent开发项目\harness-v1`
- 范围：任务书 P1-02 四件（① OIDC Provider + mock IdP；② 身份注入贯通；③ token/凭据纪律；④ 公文/会议集成样板）
- 结论：**四件全部 PASS**；全量 pytest **914 passed / 0 failed**；`GOV_AUTH_MODE` 默认仍为 `static`（现网行为不变）。
- 真实 OA/IdP、真实公文/会议系统**未接入**（无凭据/接口），属阻塞项，见 §9。

---

## 1. PASS / FAIL 总表

| # | 交付项 | 结论 | 关键证据 |
|---|---|---|---|
| ① | OIDC/OA SSO 可插拔 Provider（离线可测） | **PASS** | `authz/oidc.py`；mock IdP 授权码流离线跑通：`/v1/models` 200 + `X-Auth-Mode: oidc`；坏 token/未知 issuer → 401；缺配置/连不上 IdP → 启动期失败 |
| ② | 身份注入贯通（工具面 / 越权审计 / 跨租户） | **PASS** | 三角色工具面两两不同；越权 403 + 审计含 `tenant_id/args_digest/policy_fingerprint/matched_rule`；跨租户任务 404、跨租户用量 403 |
| ③ | token/凭据纪律 + 试点 40 人文档 | **PASS** | 扫描运行目录 0 处令牌/secret 落盘；Web 启动身份提示只写 stdout；`docs/p1-sso.md` 含 40 人映射/切换/回滚 |
| ④ | 公文/会议集成样板（接口级） | **PASS** | `tools/adapters/gov_system_stub.py`：幂等键、版本、verify 读回、篡改检出；S2 初稿回写、S3 纪要关联端到端各 1 条 |

硬约束对照：

| 约束 | 结果 |
|---|---|
| 全量 pytest 0 failed（基线 810，新增计入） | **914 passed / 0 failed**（本包新增 53 条，其余为并行 P1-01 等新增） |
| 不改既有断言/评分口径 | 仅 3 条**已过时**的「OIDC 未实现」断言改为「缺配置启动失败」（意图不变、更严格），见 §8；评分脚本未动 |
| 安全：mock 密钥仅测试、无真实凭据、默认 static | 满足；`tests/mock_idp.py` 进程内生成密钥、有专门测试；`GOV_AUTH_MODE` 默认 static |
| 不动 `_wp2_e193/demo-run`、`_envsetup-*`、`s3-eval` | 未触碰 |

---

## 2. ① OIDC 离线登录证据

原始输出：`_wp11_sso/logs/pytest-p1-sso-integration.txt`、`_wp11_sso/evidence/oidc-offline-login.json`、
`_wp11_sso/logs/oidc-offline-login.txt`（令牌已脱敏）。

```
issuer            : http://127.0.0.1:54853        （tests/mock_idp.py，进程内）
discovery         : authorization/token/jwks 三端点 + RS256
authorize         : 302 -> /callback?code=<redacted>&state=…
token             : access_token + id_token（RS256，nonce 校验通过）
claims            : user_id=oa-1001, tenant_id=t1, roles=[clerk],
                    clearance=public, dept=办公室, auth_method=oidc
GET /v1/models    : 200, X-Auth-Mode: oidc
GET /v1/usage     : 200, tenant=t1
tool lab.read_doc : 200, ok=true
```

`OIDCTokenSet.to_dict()` 默认脱敏后写入证据：

```
access_token: eyJhbGciOiJS…(len=754, sha256:42b601492c41ad34)
id_token    : eyJhbGciOiJS…(len=778, sha256:019e289d891fdd8b)
```

fail-closed 覆盖（`tests/test_authz_oidc.py`，27 passed）：
过期、`nbf` 未到、错 `iss`、错 `aud`、篡改 payload、`alg=none`、未知 `kid`、错签名、
无/坏 Bearer、discovery issuer 不一致、discovery 不可达、缺 OIDC 配置、half config、nonce/state 不匹配、
授权码重放 → 全部拒绝；`GOV_AUTH_MODE=oidc` 缺配置 → **启动期 `ValueError`**（不是运行时才炸）。

---

## 3. ② 角色 → 工具面矩阵

同一网关请求（同样的 tool + args）在三个 OA 角色下的裁决（试点策略 `_wp11_sso/evidence/pilot-policy.yaml`；
默认策略的差异是 `lab.export_report` 因 egress 白名单不含 `external.example.com` 而全员 deny，属既有 fail-closed 行为）：

| 工具（同一请求） | clerk（public） | reviewer（internal） | admin（sensitive） |
|---|---|---|---|
| `lab.read_doc` | **allow** | **allow** | **allow** |
| `lab.search_docs` | deny（clearance） | **allow** | **allow** |
| `lab.write_record` | deny（clearance） | **require_approval**（reviewer） | **require_approval**（reviewer） |
| `lab.export_report` | deny（clearance） | deny（clearance） | **require_approval**（admin） |

HTTP 实测（同一端点/同一参数，不同角色 token）：

| 请求 | clerk | reviewer | admin |
|---|---|---|---|
| `POST /v1/tasks/{id}/tool-calls` `lab.read_doc` | 200 | 200 | 200 |
| 同上 `lab.search_docs` | **403** `clearance_exceeded` | 200 | 200 |
| 同上 `lab.write_record` | **403** `clearance_exceeded` | **202** `pending_approval` | **202** `pending_approval` |

三个角色的工具面矩阵两两不同（`test_same_gateway_request_gets_different_tool_surface`）；
审批侧另有角色约束：clerk 不能审批（403），reviewer/admin 可按 `required_role` 审批。

---

## 4. 越权拒绝与审计（原始字段）

场景：`secret-reviewer`（oa-2002，`clearance=secret`）调用 `lab.export_report`。
策略首条 `deny-secret-any` 先于一切 allow 命中 → **403 policy_denied**，审计链落：

```json
{
  "kind": "decision.made",
  "tenant_id": "t1",
  "args_digest": "sha256:81fd90455088e61f7f67d114b3089f15d94a836eb64f3e61fd3965eb49a29c43",
  "policy_fingerprint": "sha256:afe537b119175f5fdc97f4414aed411a8c80016bbad53dce369f421e91c20e7d",
  "matched_rule": "deny-secret-any",
  "subject": {"user_id": "oa-2002", "tenant_id": "t1", "roles": ["reviewer"], "clearance": "secret"},
  "chain_ok": true
}
```

- `args_digest` 与 `content_digest(args)` 逐字一致；`policy_fingerprint` 与 `rt.policy.fingerprint` 一致；
- 审计事件由网关 `decision.made` 落（含 deny 路径），API 的 202 决策审计同样补了 `tenant_id/args_digest/subject`；
- 审计链 `verify_chain() == True`。

跨租户（`t2` 的 clerk）：

| 请求 | 结果 |
|---|---|
| `GET /v1/tasks/{t1_task}` | **404 `not_found`**（与"不存在"不可区分，防枚举） |
| `GET /v1/usage?tenant=t1` | **403 `policy_denied`**（跨租户用量需 admin） |
| `GET /v1/usage`（自己的 t2） | 200，`tenant=t2` |

---

## 5. ③ token / 凭据纪律

| 检查 | 结果 |
|---|---|
| access_token / id_token / client_secret 是否出现在 `runs/**`、audit、trajectory、SQLite | **0 处**（`test_tokens_and_secret_never_hit_disk`；证据 `token_discipline.leaks=[]`） |
| 审计里是否有令牌明文 | 否；只落 `subject`（user_id/tenant/roles/clearance） |
| Web 启动提示落点 | `scripts/web_server.py::print_startup_identity()` **只写 stdout**；OIDC 模式打印一次性登录 URL（不含 secret/token），static 模式打印开发 key 提示 |
| mock IdP 私钥 | 只在测试进程内存生成；`test_mock_idp_private_key_is_memory_only` 断言私钥 `d`/模数 `n` 不在任何落盘文件、且 `mock_idp.py` 无写文件 API |
| 默认模式 | `GOV_AUTH_MODE` 未设置 → `static`（`build_provider` + `test_build_provider_defaults_to_static` / `test_default_static_mode_marks_auth_mode`） |

`docs/p1-sso.md` 已写清：40 人账号 → tenant/roles/clearance 映射（30 clerk / 8 reviewer / 2 admin；
t1=28、t2=12）、真实 OA 切换的 14 个配置项、5 步切换 + 5 步回滚、令牌纪律与已知限制。

---

## 6. ④ 公文 / 会议集成样板

`tools/adapters/gov_system_stub.py`（接口级，不接真系统）：

- 统一接口：`submit_document()` / `link_meeting()` / `verify_document()` / `verify_meeting()`；
- 本地 JSON 落盘（`documents.json` / `meetings.json` / `idempotency.json`，原子写）；
- 幂等键：同键同请求 → `idempotent_replay=true`；同键异请求 → `GovSystemConflict`；
- verify 读回：从磁盘重算 `sha256:` 摘要，篡改可检出（`ok=false`）；
- 租户隔离：跨租户读同一 doc_id → `GovSystemNotFound`；跨租户写 → conflict；
- 真实系统切换：`GovSystemClient(base_url=..., credentials=...)` 走 HTTP 后端（同接口/同返回形状），
  请求带 `Authorization` 与 `Idempotency-Key`，凭据不入响应。

端到端（`tests/test_gov_system_stub.py`，10 passed）：

| 链路 | 结果 |
|---|---|
| S2 场景 API 产出初稿 → `submit_document()` 回写 → `verify_document()` | 201 初稿、版本 1、摘要一致、重放 `idempotent_replay=true` |
| S3 场景 API 产出纪要 → 回写公文 → `link_meeting(document_id=…)` → `verify_meeting()` | 关联成功、`document_linked=true`、摘要一致 |
| 篡改 `documents.json` 的 content | `verify_document().ok=false`、`digest_matches=false` |
| HTTP 后端（假传输） | URL=`base_url`、`Authorization: Bearer …`、`Idempotency-Key` 正确；secret 不在响应 |

---

## 7. 测试与复核命令

| 测试 | 命令 | 结果 |
|---|---|---|
| OIDC 单测 | `python -m pytest tests/test_authz_oidc.py -q` | **27 passed** |
| 身份注入集成（12 条原始输出在 `_wp11_sso/logs/pytest-p1-sso-integration.txt`） | `python -m pytest tests/test_p1_sso_integration.py -v` | **12 passed** |
| token 纪律 | `python -m pytest tests/test_p1_token_discipline.py -q` | **4 passed** |
| 公文/会议样板 | `python -m pytest tests/test_gov_system_stub.py -q` | **10 passed** |
| **全量** | `python -m pytest -q` | **914 passed / 0 failed**（原始输出 `_wp11_sso/logs/pytest-full-final.txt`） |

离线证据再生成：`python _wp11_sso\run_evidence.py`。
逻辑 diff：`_wp11_sso/changes.diff`；逐文件 before/after 哈希：`_wp11_sso/manifest.json`；
原文件：`_wp11_sso/backup/*.20261130-230435.bak`。

---

## 8. 变更清单与说明

**新增**

- `authz/oidc.py` — OIDCConfig/OIDCProvider（discovery/授权码/RS256/JWKS/claim 映射，零依赖）
- `tests/mock_idp.py` — 仅测试 mock IdP（discovery/jwks/authorize/token；进程内 RSA）
- `tests/test_authz_oidc.py`（27）、`tests/test_p1_sso_integration.py`（12）、
  `tests/test_p1_token_discipline.py`（4）、`tests/test_gov_system_stub.py`（10）
- `tools/adapters/gov_system_stub.py`、`docs/p1-sso.md`、本报告

**修改**

| 文件 | 改动 | 备份 |
|---|---|---|
| `api/auth.py` | OIDC 文档/注释（行为在 Provider） | `_wp11_sso/backup/auth.py.20261130-230435.bak` |
| `api/app.py` | `oidc_config` 注入；202 决策审计补身份字段；跨租户任务 404 | `…/app.py.…bak` |
| `authz/identity.py` | `build_provider("oidc")` 接真实 Provider；惰性导出 | `…/identity.py.…bak` |
| `src/gov_harness/gateway.py` | `decision.made` 补 `tenant_id/args_digest/subject` | `…/gateway.py.…bak` |
| `scripts/web_server.py` | 启动身份提示只写 stdout | `…/web_server.py.…bak` |
| `tests/test_authz_identity.py` | 2 条过时断言：OIDC 未实现 → 缺配置启动失败 | `…/test_authz_identity.py.…bak` |
| `tests/test_api_auth_mode.py` | 1 条同上 | `…/test_api_auth_mode.py.…bak` |
| `authz/README.md`、`web/README.md` | OIDC 文档更新 | `…/*-README.md.…bak` |
| `deploy/gov.env.example` | OIDC 配置样例（默认 static） | `…/gov.env.example.…bak` |

**需注意的既有口径变化**：

1. `src/gov_harness/gateway.py` 的审计字段使 `scenarios.e2e.boundary` 的 `src` 快照由
   `sha256:7358865b…` 变为 `sha256:b0972850…`；`tests/test_scenario_pipeline.py` 常量已由 p1-gateway
   按 old→new 更新，本包未再改该文件，也不再改 gateway.py。
2. 三条「OIDC 未实现」断言改为「缺配置/连不上 IdP → 启动期 `ValueError`」；断言意图（fail-closed）
   不变且更严格，属于实现落地后的必要更新，不是放宽。
3. `_require_task` 新增跨租户 404：此前 tenant claim 不参与任务读隔离，属安全收紧；既有测试全部通过。

---

## 9. 阻塞项（需要外部输入，非本机可解）

1. **真实 OA/IdP 凭据/协议细节**：issuer、client_id/secret、回调地址、签名算法、claim 结构（tenant/roles/clearance）、
   OA 侧账号与岗位组。没有这些只能证明「换配置即接」，不能证明真实 OA 登录成功。
2. **真实公文/会议系统 API**：`gov_system_stub` 的接口与幂等/verify 语义已定；
   真实系统需提供 `base_url` + 凭据 + 字段映射（doc_id/meeting_id/正文/幂等键），并确认 409/404 语义。
3. **Web 浏览器 SSO 会话**：`/sso/callback` 未实现（需 OA 注册回调并确定 cookie/session 方案）；
   当前 Web 仍是静态开发 key，生产必须前置 OIDC 网关或完成该改造。
4. **无 refresh token / 吊销列表**：access_token 到期需重登；离岗/改密依赖 OA 侧 + 短 TTL（试点 ≤ 15 分钟）。
