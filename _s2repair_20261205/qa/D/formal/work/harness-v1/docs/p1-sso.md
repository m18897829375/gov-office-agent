# P1-02 SSO / OIDC 接入（试点 40 人）

> 范围：本机能做的四件——① OIDC 可插拔 Provider + 本地 mock IdP；② 身份注入贯通（工具面/越权审计/跨租户）；
> ③ token/凭据纪律；④ 公文/会议集成样板。**真实 OA/IdP、真实公文/会议系统未接入**（见 §10 阻塞项）。
>
> 默认行为不变：`GOV_AUTH_MODE` 缺省仍为 `static`，现网静态 key 不受影响；OIDC 是**显式开启**的另一模式。

---

## 1. 架构与身份流

```
浏览器 / OA 门户                    gov-harness                         策略/工具面
     │  ① GET /authorize               │                                    │
     │ ───────────────────────────────►│  authz/oidc.py                     │
     │  ② 302 redirect_uri?code&state  │  - discovery / JWKS                 │
     │ ◄───────────────────────────────│  - RS256 验签（标准库）              │
     │  ③ POST /token (code+nonce)     │                                    │
     │ ───────────────────────────────►│  ④ access_token (RS256 JWT)         │
     │                                 │ ──► api/auth.authenticate()         │
     │                                 │      claims → PrincipalClaims       │
     │                                 │      → Subject{user_id, tenant_id,  │
     │                                 │        roles, clearance}            │
     │                                 │ ──────────────────────────────────► │ policy.decide()
     │                                 │                                    │ 工具面 / 审批 / 审计
```

- **认证**只发生在 `api/auth.py` → `authz`；**授权**仍由 `policy/` 与 API 端点角色检查负责，二者不混。
- OIDC 的 `issuer` 必须与 discovery 文档逐字一致（防 mix-up）；只接受 **RS256**，`none`/HS256 一律 401。
- 无 token / 坏 token / 未知 issuer / JWKS 不可达 → `401 unauthenticated`；**任何失败都不会落到 static 兜底**。

代码位置：

| 文件 | 作用 |
|---|---|
| `authz/oidc.py` | `OIDCConfig` / `OIDCProvider`：discovery、授权码流、RS256/JWKS、claim 映射（零第三方依赖） |
| `authz/identity.py` | `build_provider(mode="oidc")`：启动期装配 + discovery 预热；`OIDCProvider` 惰性导出 |
| `api/auth.py` | Bearer → Provider → `Principal`/`Subject`；错误统一 401 |
| `api/app.py` | `create_app(..., auth_mode="oidc", oidc_config=...)`；身份注入贯通到任务/审批/审计/租户隔离 |
| `tests/mock_idp.py` | **仅测试**的最小 IdP（discovery/JWKS/authorize/token） |

---

## 2. 配置项（全部走环境变量，凭据不落盘）

| 变量 | 必填 | 说明 |
|---|---|---|
| `GOV_AUTH_MODE` | 否 | `static`（默认）/ `hmac` / `oidc` |
| `GOV_OIDC_ISSUER` | oidc 必填 | IdP issuer，如 `https://oa.example/realms/gov`；必须与 discovery 的 `issuer` 一致 |
| `GOV_OIDC_CLIENT_ID` | oidc 必填 | OA 侧登记的本系统 client id（默认也是 audience） |
| `GOV_OIDC_CLIENT_SECRET` | 视认证方式 | `client_secret_post`（默认）/`client_secret_basic` 必填；public client 用 `none` 可不填 |
| `GOV_OIDC_AUDIENCE` | 否 | 默认等于 `client_id`；IdP 使用独立 audience 时配置 |
| `GOV_OIDC_REDIRECT_URI` | 否 | 回调地址；必须与 OA 登记值完全一致 |
| `GOV_OIDC_SCOPES` | 否 | 默认 `openid profile`（空格分隔） |
| `GOV_OIDC_DISCOVERY_URL` | 否 | 默认 `{issuer}/.well-known/openid-configuration`；IdP 路径不同时覆盖 |
| `GOV_OIDC_LEEWAY_S` | 否 | 时钟偏移容忍，默认 60 秒 |
| `GOV_OIDC_TIMEOUT_S` | 否 | discovery/JWKS/token 超时，默认 5 秒 |
| `GOV_OIDC_JWKS_CACHE_S` | 否 | JWKS 缓存秒数，默认 300；未知 `kid` 会强制刷新一次 |
| `GOV_OIDC_TOKEN_AUTH_METHOD` | 否 | `client_secret_post`（默认）/`client_secret_basic`/`none` |
| `GOV_OIDC_CLAIM_MAP` | 否 | JSON，覆盖 claim 名（见 §3） |
| `GOV_OIDC_DEFAULT_CLEARANCE` | 否 | OA 不签发 clearance 时的**显式**兜底；不设则缺 claim → 401 |
| `GOV_OIDC_REQUIRE_NONCE` | 否 | 默认 `1`；授权码流必须带 nonce |

启动失败（fail-closed）：

- 只配了 `GOV_OIDC_ISSUER` / `GOV_OIDC_CLIENT_ID` 之一 → `ValueError`（不静默半配）；
- discovery 连不上、返回非 JSON、`issuer` 不一致、无可用 RS256 JWKS → 启动期 `ValueError`；
- `client_secret_*` 认证方式却没有 secret → 启动期 `ValueError`。

---

## 3. claim 映射（OA → 网关 Subject）

默认 claim 名：

| 网关字段 | 默认 claim | 别名兜底 |
|---|---|---|
| `user_id` | `sub` | `user_id` / `preferred_username` |
| `tenant_id` | `tenant_id` | `tenant` / `org_id` |
| `roles` | `roles` | `groups` / `realm_access.roles` |
| `clearance` | `clearance` | 无（可由 `GOV_OIDC_DEFAULT_CLEARANCE` 显式兜底） |
| `dept` | `dept` | 无（仅透传，不参与授权） |

- `roles` 支持 list，也支持 **空格/逗号分隔字符串**（OA/Keycloak 常见形态）；
- claim 名可用 `GOV_OIDC_CLAIM_MAP` 覆盖，支持 `a.b` 嵌套路径：

```powershell
# Keycloak（realm roles + 组织）
$env:GOV_OIDC_CLAIM_MAP = '{"tenant_id":"org_id","roles":"realm_access.roles","clearance":"clearance"}'

# 政务 OA（自建 IdP，groups 里放角色）
$env:GOV_OIDC_CLAIM_MAP = '{"tenant_id":"tenant","roles":"groups"}'
```

- `clearance` 只接受 `public / internal / sensitive / secret`；**非法值/缺失 → 401**；
- **不静默提权**：OIDC 模式没有"缺 tenant 记 default"的宽松口径（那是 static key 的兼容行为）。

---

## 4. 试点 40 人账号 → tenant / roles / clearance

### 4.1 总量与分工

| tenant | 范围 | clerk | reviewer | admin | 小计 |
|---|---|---|---:|---:|---:|---:|
| `t1` | 县局机关 | 20 | 6 | 2 | 28 |
| `t2` | 分局 | 10 | 2 | 0 | 12 |
| **合计** | | **30** | **8** | **2** | **40** |

### 4.2 账号命名（OA 侧主键 = `sub`）

| 账号区间 | 角色 | tenant | clearance | 说明 |
|---|---|---|---|---|
| `oa-1001` – `oa-1030` | `clerk` | `oa-1001..1020`→`t1`；`1021..1030`→`t2` | `public` | 起草/查询；只能读自己租户任务 |
| `oa-2001` – `oa-2008` | `reviewer` | `2001..2006`→`t1`；`2007..2008`→`t2` | `internal` | 审核/驳回/批准；`internal` 才能调 `lab.search_docs` |
| `oa-9001` – `oa-9002` | `admin` | `t1` | `sensitive` | 审批台管理、跨租户**用量**查询；不跨租户读任务 |

- `roles` 由 OA 岗位组映射：`gov-clerk`→`clerk`、`gov-reviewer`→`reviewer`、`gov-admin`→`admin`；
- `clearance` 由 OA 安全属性映射：科员→`public`，审核岗/科长→`internal`，管理员/领导→`sensitive`；
- **`secret` 不通过 SSO 发放**：密级 `secret` 的文档仍走离线流程（策略 `deny-secret-any` 先于一切 allow）；
  这就是"最小权限"的默认：任何 OA 账号都不会因为接 SSO 而自动获得 secret 能力。

### 4.3 tenant 来源

`tenant_id` 直接取 OA 组织架构的**机构编码**（`org_id`/`tenant`），试点只开 `t1`/`t2` 两个值；
新增机构 = 在 OA 分组里加人 + 网关策略无需改（租户隔离按 claim 生效）。跨租户：

- `GET /v1/tasks/{id}`：非本租户 → **404**（不区分"不存在/无权"，防枚举）；
- `GET /v1/usage?tenant=...`：跨租户需 `admin`，否则 **403**；
- 审批队列按任务租户过滤（`/v1/approvals` 既有逻辑）。

### 4.4 账号开通 / 离岗

- 开通：OA 建号 → 加入岗位组 → 首次登录自动生效（网关不建本地账号）；
- 调岗：改 OA 组/机构编码，下一次登录生效（无缓存角色；JWKS 缓存不影响 claim）；
- 离岗：OA 停用账号；当前 access_token 在 `exp` 前仍有效（见 §7 已知限制），
  因此试点把 **access_token TTL 设为 ≤ 15 分钟**，并在 OA 侧支持吊销/改密强制重登。

---

## 5. 切换到真实 OA：配置与步骤

1. **在 OA/IdP 登记 client**：类型 public/confidential、回调 `https://<网关域名>/sso/callback`、
   授权码模式、scope `openid profile`、签名算法 RS256；
2. **注入环境变量**（`deploy/gov.env` 或 systemd `EnvironmentFile`，权限 0600）：

```powershell
$env:GOV_AUTH_MODE            = "oidc"
$env:GOV_OIDC_ISSUER          = "https://oa.example/realms/gov"
$env:GOV_OIDC_CLIENT_ID       = "gov-harness"
$env:GOV_OIDC_CLIENT_SECRET   = "<从 OA 控制台取，勿写进仓库/报告>"
$env:GOV_OIDC_REDIRECT_URI    = "https://gw.example/sso/callback"
$env:GOV_OIDC_SCOPES          = "openid profile"
$env:GOV_OIDC_CLAIM_MAP       = '{"tenant_id":"org_id","roles":"groups","clearance":"clearance"}'
$env:GOV_OIDC_LEEWAY_S        = "60"
```

3. **启动自检**（discovery 在启动期完成；失败即不启动）：

```powershell
python -c "from authz.oidc import OIDCConfig, OIDCProvider; OIDCProvider(OIDCConfig.from_env()).load_discovery(); print('discovery ok')"
```

4. **claims 验收**（先用 1 个测试账号）：登录拿 token，确认 `sub/tenant/roles/clearance` 与 §4 表一致；
   `GET /v1/usage` 返回本租户；同一账号访问别的租户任务必须 404；
5. **灰度**：先放 3 个账号（clerk/reviewer/admin 各 1），观察 401 率、审批台、审计字段；
6. **全量**：40 人切完，保留静态 key 只用于回滚窗口（见 §6）。

示例登录 URL（Web 启动时打印到 stdout，见 §7）：

```
https://oa.example/realms/gov/protocol/openid-connect/auth?response_type=code&client_id=gov-harness
  &scope=openid+profile&state=...&nonce=...&redirect_uri=https%3A%2F%2Fgw.example%2Fsso%2Fcallback
```

---

## 6. 回滚（必须预演）

| 步骤 | 操作 | 验收 |
|---|---|---|
| 1 | `GOV_AUTH_MODE=static`，恢复原 `GOV_API_KEYS` | 重启成功；旧静态 key 200；OIDC token 401 |
| 2 | 保留旧 key **≥ 24h**（覆盖一个工作日） | 业务无感；401 率不升高 |
| 3 | OA 侧保持 client 可用但停用回调 | 防止误切回时登录失败 |
| 4 | 复核审计链 `audit.verify_chain()` 与 `X-Auth-Mode` 分布 | 切换前后审计连续、无断链 |
| 5 | 确认无新增数据迁移 | 租户/角色只来自 token，不落业务表，回滚无需迁移 |

> 回滚**不改代码**，只改环境变量并重启；`GOV_AUTH_MODE` 默认仍是 `static`，所以"不配置"就是安全默认。

---

## 7. token / 凭据纪律

1. **Web 启动期只打印到 stdout**：`scripts/web_server.py::print_startup_identity()`
   - `oidc` 模式打印**一次性登录 URL**（含 state/nonce，**不含** client_secret/access_token）；
   - `static` 模式只打印开发 key 提示（仅本地演示）；
   - 不写日志文件、不写 `runs/**`、不进报告/证据；`state`/`nonce` 只存在于内存与本进程 stdout。
2. **令牌不进审计/轨迹/状态库**：`OIDCTokenSet.to_dict()` 默认脱敏（前缀 + 长度 + sha256 前缀）；
   审计只落 `subject`（user_id/tenant/roles/clearance），不落 Bearer。
3. **响应不回显**：`401` 文案不包含 token；`WWW-Authenticate` 不返回上游错误体。
4. **日志**：uvicorn 默认 access log 只记 method/path/status，不含 `Authorization`；禁止自建请求体日志。
5. **Web 的 `#key=` 一键登录**仅限本地演示：URL 片段会进浏览器历史/代理日志/截图，**生产禁用**；
   生产 Web 必须走 OA 门户 SSO（或前置 OIDC 网关）。
6. **密钥管理**：`GOV_OIDC_CLIENT_SECRET` 由部署系统注入（0600 env 文件 / K8s Secret），
   本仓库不存任何真实凭据；mock IdP 的 RSA 私钥只在测试进程内存生成，不落盘、不打印。
7. **轮换**：OA 侧轮换签名密钥后，网关遇到未知 `kid` 会强制刷新 JWKS 一次；
   client_secret 轮换按"先加新、再删旧"发布（本版单 secret，需重启）。

---

## 8. mock IdP（仅测试，禁止生产启用）

- 位置：`tests/mock_idp.py`（**不在** `authz/` 生产路径，也不由任何启动脚本加载）；
- 端点：`/.well-known/openid-configuration`、`/jwks`、`/authorize`、`/token`；
- 用户：`clerk` / `reviewer` / `admin` / `clerk-t2` / `secret-reviewer`（合成数据）；
- RSA 私钥在测试进程内生成（2048-bit，纯标准库），**不写文件、不进日志**；
- 运行：

```powershell
python -m pytest tests/test_authz_oidc.py tests/test_p1_sso_integration.py tests/test_p1_token_discipline.py -q
```

---

## 9. 测试与证据（本机）

| 验证 | 命令 | 结果 |
|---|---|---|
| OIDC 单测（discovery/授权码/RS256/claims） | `python -m pytest tests/test_authz_oidc.py -q` | 27 passed |
| 身份注入贯通（工具面/审计/跨租户） | `python -m pytest tests/test_p1_sso_integration.py -q` | 12 passed |
| token 纪律 | `python -m pytest tests/test_p1_token_discipline.py -q` | 3 passed |
| 公文/会议样板 | `python -m pytest tests/test_gov_system_stub.py -q` | 10 passed |
| 全量回归 | `python -m pytest -q` | 0 failed（见 `P1-02-REPORT.md`） |

离线登录证据（真实执行输出，令牌已脱敏）：`_wp11_sso/evidence/oidc-offline-login.json`。

---

## 10. 已知限制与阻塞项

**本版不做（诚实清单）**：

- 无 refresh token / silent renew：access_token 过期需重新登录（试点 TTL ≤ 15 分钟）；
- 无 RP-initiated logout、无 token 吊销列表：离岗/改密依赖 OA 侧与短 TTL；
- 无 DPoP/mTLS；无多 IdP 联邦（一个进程一个 issuer）；
- Web UI 的 `/sso/callback` 只打印入口 URL，**未实现浏览器会话**（见阻塞项）；
- `secret` 密级不通过 SSO 发放（设计如此）。

**阻塞项（需要外部输入）**：

1. **真实 OA/IdP 凭据**：issuer、client_id、client_secret、回调地址、签名算法、claim 结构；
   没有这些只能保证"换配置即接"，不能证明真实 OA 登录成功；
2. **公文/会议系统 API**：`tools/adapters/gov_system_stub.py` 的接口形状已定，
   真实系统需提供 `base_url` + 凭据 + 字段映射（doc_id/meeting_id/正文/幂等键），
   当前只做了本地 JSON 与（可注入传输的）HTTP 适配层；
3. **Web SSO 会话**：需要 OA 注册 `/sso/callback` 并确认 cookie/session 方案后实现；
   当前 Web 仍是静态开发 key（右上角切换），生产必须前置 OIDC 网关或完成该会话改造。
