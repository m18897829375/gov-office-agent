# authz —— 身份适配层（T34）

> 目标：把身份从"环境变量里塞一个 subject"变成**可插拔的 凭据 → Principal → Subject**。
> 本层只做**认证**（你是谁）与**主体规范化**；授权（能做什么）仍由 `policy/` 的 PDP 与 API 端点角色检查负责。

---

## 1. 数据结构

`PrincipalClaims`（`authz/identity.py`）：

| 字段 | 说明 |
|---|---|
| `user_id` | 来自 claim `sub` 或 `user_id`，非空 |
| `tenant_id` | 来自 `tenant_id` 或 `tenant`；**HMAC 模式必须显式给出**，静态 key 模式缺省为 `default`（兼容 M6） |
| `roles` | 非空字符串列表（内部去重为 `frozenset`） |
| `clearance` | `public / internal / sensitive / secret`（大小写不敏感，非法值拒绝） |
| `dept` | 可选部门 |
| `auth_method` | `static / hmac / dev`，会回显在响应头 `X-Auth-Mode` |
| `key_id` | 静态 key 的前 4 位掩码；HMAC 为 `None` |
| `expires_at` | 令牌 `exp`（秒）；静态 key 为 `None` |

`PrincipalClaims → gov_harness.models.Subject` 由 `api/auth.subject_from_mapping` 统一收口，
**任何缺字段/非法值都抛 `AuthzError("unauthenticated")`，不静默补默认值**。

---

## 2. Provider

| 模式（`GOV_AUTH_MODE`） | 实现 | 状态 | 用途 |
|---|---|---|---|
| `static`（默认） | `StaticKeyProvider` | ✅ | 本地试点：`GOV_API_KEYS`（JSON: key → claim） |
| `hmac` | `HMACTokenProvider` | ✅ | 内网签发 HS256 令牌（标准库实现，无 PyJWT） |
| `oidc` | `OIDCProvider`（`authz/oidc.py`） | ✅ | OA/Keycloak 授权码流 + RS256/JWKS；缺配置/连不上 IdP → 启动期失败 |

### HMAC（HS256）令牌

三段式 `header.payload.signature`，与 JWT 兼容：

```json
{"alg":"HS256","typ":"JWT"}
{"sub":"u-1","tenant_id":"t1","roles":["clerk"],"clearance":"internal","iss":"gov-identity","aud":"gov-api","exp":1800000600}
```

校验顺序：**结构 → `alg` 必须精确等于 `HS256`（`none` 一律拒绝）→ 签名（`hmac.compare_digest`）
→ `exp` / `nbf`（含 `leeway_s`）→ `iss` / `aud` → claim 映射**。

配置（env）：

| 变量 | 必填 | 说明 |
|---|---|---|
| `GOV_AUTH_MODE` | 否 | `static`（默认）/ `hmac` / `oidc` |
| `GOV_AUTH_HMAC_SECRET` | hmac 必填 | 共享密钥；**不得落盘、不得进日志** |
| `GOV_AUTH_ISS` / `GOV_AUTH_AUD` | 建议 | 配置后严格比对；不配置则跳过该项校验 |

本地签发（测试/开发工具，**生产由身份系统签发**）：`authz.identity.issue_hs256(claims, secret, ttl_s=...)`。

### OIDC（RS256 / 授权码流）

`authz/oidc.py` 用**标准库**实现（`pow` + `hashlib`，不引入 PyJWT/cryptography）：

1. **discovery**：`{issuer}/.well-known/openid-configuration`，`issuer` 必须逐字一致；
2. **授权码流**：`authorization_url()` 带 `state`/`nonce`；`exchange_code()` 换 token 并校验 `state`/`nonce`；
3. **令牌校验**：只接受 RS256（`none`/HS256 拒绝），JWKS 取 `kid` 公钥，校验 `iss`/`aud`/`exp`/`nbf`/`iat`；
4. **claim 映射**：`sub/tenant_id|tenant|org_id/roles|groups|realm_access.roles/clearance/dept`，
   可用 `GOV_OIDC_CLAIM_MAP` 覆盖（支持 `a.b` 嵌套）；缺字段/非法值 → 401。

配置（env）：

| 变量 | 必填 | 说明 |
|---|---|---|
| `GOV_OIDC_ISSUER` / `GOV_OIDC_CLIENT_ID` | oidc 必填 | IdP issuer 与 client id |
| `GOV_OIDC_CLIENT_SECRET` | 视认证方式 | `client_secret_post`（默认）需要 |
| `GOV_OIDC_AUDIENCE` / `GOV_OIDC_REDIRECT_URI` / `GOV_OIDC_SCOPES` | 否 | 默认为 client_id / 无 / `openid profile` |
| `GOV_OIDC_DISCOVERY_URL` / `GOV_OIDC_JWKS_CACHE_S` | 否 | discovery 地址、JWKS 缓存秒数 |
| `GOV_OIDC_CLAIM_MAP` / `GOV_OIDC_DEFAULT_CLEARANCE` | 否 | claim 覆盖；clearance 显式兜底（不设则缺失即 401） |

**mock IdP 只在 `tests/mock_idp.py`**（测试进程内生成 RSA 密钥，不落盘、不打印）；
真实 OA 的接入步骤、40 人账号映射、回滚与 token 纪律见 `docs/p1-sso.md`。

### 为什么不再走"网关注入可信头"

原方案（APISIX/Kong 验完 OIDC 后注入 `X-Auth-User/Tenant/Roles`）仍可作为部署选项，但需要额外信任边界
（后端必须只接受来自网关的连接），且无法离线验收。本版直接由应用验 RS256，**减少一跳信任**；
如后续确实前置 OIDC 网关，可再补 `TrustedHeaderProvider`（当前未实现）。

---

## 3. 与 Keycloak 的关系（T1 的 E=Keycloak + OPA）

- **T1 的判定不变**：生产建议 Keycloak 做身份源、OPA 做策略；本层是**两者之间的适配缝**；
- Keycloak 是 JVM 服务，离线内网部署代价高（另需 DB），因此本版**不把它拉进运行时**；
- 一旦内网确认要接，按上面两条路径之一补 Provider，`api/app.py` 只换 `auth_mode`，不改端点。

---

## 4. 密钥管理

| 方式 | 适用 | 备注 |
|---|---|---|
| 环境变量（`GOV_AUTH_HMAC_SECRET`） | 试点/容器 | 由部署系统注入（systemd `EnvironmentFile`、K8s Secret） |
| 文件（`0600`，`deploy/gov.env`） | 单机内网 | 本层不读文件，由 `EnvironmentFile` 注入 |
| 密钥管理服务 | 规模化 | 需在部署侧实现，本层只消费注入后的 env |

- **不打印凭据**：本层与 `api/auth.py` 均不写日志；`key_id` 只保留前 4 位；
- 轮换：`GOV_AUTH_HMAC_SECRET` 变更后旧令牌立即失效；OIDC 签名密钥轮换由 JWKS 未知 `kid` 触发的强制刷新覆盖。

---

## 5. 已知限制（诚实清单）

1. **HMAC 只实现 HS256**；OIDC 只实现 RS256（不支持 ES256/加密 token）；均无吊销列表；
2. **无吊销/黑名单**：只能靠短 `exp`；OIDC 无 refresh token；
3. **无 `nbf` 时钟偏移**以外的宽容；`leeway_s` 需显式配置；
4. **`dept` 只透传**，未参与授权（角色/密级才参与）；
5. **dev 旁路**（`GOV_API_DEV_SUBJECT=1`）仅供开发：它绕过一切凭据校验，**生产必须关闭**（`deploy/gov.env.example` 默认注释）；
6. **OIDC 无浏览器会话**：`authz` 只提供 `authorization_url()/exchange_code()`，Web 的 `/sso/callback` 尚未实现（见 `docs/p1-sso.md` §10）。

---

## 6. 测试

```bash
python -m pytest harness-v1/tests/test_authz_identity.py -q   # 单测：HS256/静态 key/工厂
python -m pytest harness-v1/tests/test_api_auth_mode.py -q    # API 集成：401/200/dev/启动期失败
python -m pytest harness-v1/tests/test_authz_oidc.py -q       # OIDC 单测（mock IdP）
python -m pytest harness-v1/tests/test_p1_sso_integration.py -q
```

覆盖：合法令牌、篡改 payload、篡改签名、过期、`nbf` 未到、错 `iss`、错 `aud`、缺 `exp`、
`alg=none`、错密钥、缺 tenant、非法 clearance、空 roles、静态 key 正常/未知 key、工厂、
OIDC discovery/授权码/state/nonce/RS256/claim 映射、启动期 fail-closed。
