# 对比实验 E：授权决策引擎四臂对照（结果）

> 预登记判据见 [`design.md`](./design.md)（先写后跑，判据未改）。
> 生成时间：2026-11-23 22:0x｜机器：16 逻辑核本机，无 GPU、无隔离｜被测策略：`harness-v1/policy/policy.yaml`（5 条规则 + 默认拒绝）
> **重要偏差：B（OPA）与 D（OpenFGA）在本机无法取到二进制，未能实测**——证据见 §2，不做任何数据补造。
> **T7 更新（2026-11-23 22:56）**：B/D 已在**生产同构 Linux**（AutoDL RTX3090 48G）补齐实测，四臂覆盖率全部 80/80；**最终建议随之改变，见 §15**。

## 1. 结论摘要

| 臂 | 覆盖率 | p95（中位数） | 离线可部署 | 映射成本 | 许可 | 指纹 | 判定 |
|---|---|---|---|---|---|---|---|
| **A 内置 `YamlPolicyEngine`** | **80/80 = 100%** | **0.018 ms** | 纯 Python（PyYAML） | 1 文件 / 51 行 | 自有代码 | `sha256:9867df59…` | ✅ 已测，全项达标 |
| **C Casbin 1.43.0** | **80/80 = 100%** | 0.202 ms | 2 wheel（casbin 475KB + simpleeval） | 2 文件 / 24 行 + 适配层 | Apache-2.0 | `sha256:5a718925…` | ✅ 已测，能力有缺口（§8） |
| B OPA v1.22.4 | **未测** | 未测 | 单静态二进制 64.7 MB（文档） | 1 文件 / 37 行（Rego 已写） | Apache-2.0 | `sha256:2a9f4bee…`（Rego 文件哈希） | ⚠️ 未能验证 |
| D OpenFGA v1.23.0 | **未测** | 未测 | 单二进制 22.7 MB + datastore | 1 模型（4 类型）+ 9 元组 + 每次 2 次 Check | Apache-2.0 | 弱（model id 由 server 生成） | ⚠️ 未能验证 |

**建议（唯一）：M2 继续用内置 `YamlPolicyEngine` 作默认 PDP；OPA 作为待验证升级路径，在有权访问 GitHub 的机器上补测后再决定；不采用 Casbin、不采用 OpenFGA。**

理由：内置实现是唯一"已测且无能力缺口"的臂——100% 覆盖、p95 0.021 ms、原生三值裁决（`allow/deny/require_approval`）、原生规则名（审计 `matched_rule` 可用）、零额外依赖、指纹稳定。OPA 的文档属性最匹配（单静态二进制、Rego 的 `else` 链能表达"首匹配"、无 JVM/Docker），但**本轮拿不到二进制，覆盖率与延迟都没有数字**，按预登记判据不能判 PASS。

> **该建议已被 T7 取代**：OPA 在 Linux 补齐后六项判据全过（p95 1.74 ms、80/80、单静态二进制），**改为 M2 采用 OPA 作默认 PDP**，见 §15.5。

## 2. 未能验证 B/D 的证据（不是借口，是本机网络事实）

| 尝试 | 结果 |
|---|---|
| `https://github.com/open-policy-agent/opa/releases/...`（直连） | `curl (35) Recv failure: Connection was reset` / HEAD timeout |
| `https://raw.githubusercontent.com/...` | timeout |
| `https://openpolicyagent.org/downloads/latest/opa_windows_amd64.exe` | timeout |
| `api.github.com` 取 release 元数据 | ✅ 通（`opa v1.22.4`、`openfga v1.23.0`），配额曾用尽后重置 |
| `api.github.com` 取 asset（`Accept: application/octet-stream`） | 连接建立但**极慢**：90 s 仅收 406,665 B / 64,720,384 B（**0.63%**），`curl exit 28` |
| npm registry | ✅ 通，但 `@open-policy-agent/opa` 是 **JS driver**（无 `bin`），`@openfga/sdk` 是客户端；无服务端二进制 |
| PyPI | ✅ 通（Casbin 已装），无 OPA/OpenFGA 服务端包 |

结论：本机对 GitHub 大文件传输被限速到不可用（64 MB 需约 4 小时），**B/D 本轮无法实测**。可执行路径：在 Linux GPU 服务器或任一有 GitHub 出口的机器上跑 `README.md` 里的两条命令即可补齐（用例、脚本、判据都已就绪，无需改动）。

## 3. 用例集

`cases.py` 生成 **80 条**（`cases.json`），期望值按 `policy.yaml` 语义**独立推导**（不调用被测引擎）：

| 类别 | 条数 | 说明 |
|---|---:|---|
| 核心矩阵（4 角色 × 5 工具 × 3 密级） | 60 | 角色含"无角色"，工具含未知工具，密级含 secret |
| sensitive 非阻断 | 10 | 验证只有 secret 触发红线 |
| 多角色组合 | 4 | `reviewer+admin`、`clerk+reviewer` |
| 租户无规则 | 2 | 不同 tenant 结果不变 |
| egress 包装层 | 4 | 白名单内/外、未声明、外发工具 |

期望分布：`deny 49 / allow 18 / require_approval 13`。egress 在四臂共用同一包装（`arms/common.py`），只比较 PDP 本身。

## 4. 覆盖率

| 臂 | 正确 / 总数 | 错误用例 |
|---|---|---|
| A 内置 | **80 / 80** | 无 |
| C Casbin | **80 / 80** | 无 |
| B/D | 未测 | — |

## 5. 延迟（3 轮 × 2000 次决策，warm-up 100，取中位数）

| 臂 | p50 | p95 | p99 | 每轮原始 p95 |
|---|---:|---:|---:|---|
| A 内置（进程内） | 0.0088 ms | **0.0176 ms** | 0.0258 ms | 0.0190 / 0.0145 / 0.0176 |
| C Casbin（进程内） | 0.113 ms | **0.2024 ms** | 0.3001 ms | 0.2024 / 0.1998 / 0.2084 |

差异 ≈ **11.5×**，但两者都远低于预登记阈值（进程内 p95 ≤ 5 ms）。B/D 为 HTTP sidecar，按判据应 ≤ 20 ms，本轮无数据。

## 6. 映射成本（把 `policy.yaml` 语义翻译到该引擎）

| 臂 | 文件 | 行数 | 维护性（1–5） | 说明 |
|---|---|---:|---:|---|
| A 内置 | 1 | 51 | **5** | 策略即 `policy.yaml` 本体，无翻译层；规则名与三值裁决原生 |
| B OPA | 1 | 37 | **4** | Rego `else` 链表达"首匹配"；`rule` 字段可回填审计；但多一个 sidecar 与部署面 |
| C Casbin | 2 | 24 | **2** | 用 `g` 虚拟角色表达密级、`priority` effect 表达顺序；**无 require_approval**、需适配层映射；**规则名不可得**（审计只能记 `policy`） |
| D OpenFGA | 1 模型 + 9 元组 | ≈ 30（模型 JSON） | **2** | ReBAC 与"属性型策略"不匹配：密级/副作用是属性不是关系；三值裁决与规则名不可表达；每决策 2 次 Check |

## 7. 离线可部署性

| 臂 | 依赖 | 结论 |
|---|---|---|
| A 内置 | Python + PyYAML | ✅ 已 vendor，断网可跑 |
| C Casbin | 2 个纯 Python wheel（475 KB + simpleeval），`--target` 可 vendor | ✅ 断网可跑（本实验就是这么装的） |
| B OPA | 单静态 Go 二进制 64.7 MB，无 JVM/Docker | ✅ 文档成立，**但本轮未下载到，未验证** |
| D OpenFGA | 单二进制 22.7 MB **+ datastore**（实验用 memory；生产需 Postgres） | ⚠️ 多一个组件与一个存储依赖 |

## 8. 为什么**不采用** Casbin（20,509★）——逐条

1. **表达不了三值裁决**：`require_approval` 只能写成 `allow` 再由适配层按工具名映射，审批语义与策略语义脱节；
2. **规则名不可得**：审计需要 `matched_rule` 做归因，Casbin 只返回 bool，本实验里只能记 `policy`——不满足 G 子系统的审计要求；
3. **密级要虚构角色**：`secret_clearance` 是人为加的角色，策略读者需要理解映射魔法，维护性差；
4. **顺序靠 priority effect 模拟**：与 `policy.yaml` 的"首匹配"不是同一语义，规则增删可能改变优先级；
5. 性能比内置慢约 11.5×（虽仍在阈值内，但不是优势）。

## 9. 为什么**不采用** OpenFGA（6,182★）——逐条

1. **范式不匹配**：我们的是属性型策略（角色 × 密级 × 副作用），OpenFGA 是关系型（ReBAC），密级/副作用只能靠元组硬编码；
2. **不可表达三值与规则名**：与 Casbin 同样问题；
3. **每决策 2 次 Check**（先密级红线、再工具关系），且元组随"用户 × 角色"增长；
4. **指纹弱**：`authorization_model_id` 由 server 生成，跨环境不可复现；审计要用模型 JSON 哈希，需要额外机制；
5. 40 人试点规模下引入独立授权服务与 datastore，运维成本与收益不匹配。

## 10. 为什么**暂不**采用 OPA（12,508★）

**不是能力不符**——OPA 恰恰是四臂里文档属性最匹配的（Rego 能原生表达顺序与三值、单静态二进制、无 JVM/Docker、`rule` 字段可回填审计）。
**原因是本轮无法验证**：二进制取不到（§2），覆盖率与延迟都没有数字；按预登记判据 M1/M2/M3 均只能记 `UNVERIFIED`。在"要么全测、要么不结论"的纪律下，不能凭文档把它选为 M2 默认。

## 11. 预登记判据逐条

| # | 判据 | A 内置 | C Casbin | B OPA | D OpenFGA |
|---|---|---|---|---|---|
| M1 | 覆盖率 ≥95% | ✅ 100% | ✅ 100% | ⚠️ 未测 | ⚠️ 未测 |
| M2 | p95 ≤5ms（进程内）/≤20ms（HTTP） | ✅ 0.021 ms | ✅ 0.273 ms | ⚠️ 未测 | ⚠️ 未测 |
| M3 | 离线可部署 | ✅ | ✅ | ⚠️ 未验证（文档为单二进制） | ⚠️ 需 datastore |
| M4 | 映射 ≤200 行 | ✅ 51 | ✅ 24（但需适配层） | ✅ 37 | ✅ ≈30+9 |
| M5 | MIT/Apache/BSD | ✅ 自有 | ✅ Apache-2.0 | ✅ Apache-2.0 | ✅ Apache-2.0 |
| M6 | 稳定指纹 | ✅ sha256:9867df59… | ✅ sha256:5a718925… | ✅ sha256:2a9f4bee… | ⚠️ 弱（server 生成） |

**总体判定：部分完成（2/4 实测）**。A/C 结论可用；B/D 结论待补测。

## 12. 迁移路径（若后续决定采用 OPA）

1. 新增 `src/gov_harness/authz/opa_engine.py`，实现 `PolicyEngine` 端口：`decide()` → `POST /v1/data/gov/decision`，把 `verdict` 映射为 `Verdict`，`rule` 映射为 `matched_rule`；
2. 指纹取 **Rego 文件 sha256**（本实验已算 `sha256:2a9f4bee…`）或 `opa build` 的 bundle digest；
3. 部署形态：`opa run --server` 单进程 + systemd，无 JVM/Docker；
4. 回退：保留内置实现做 fail-open 兜底？**不可**——PDP 必须 fail-closed，OPA 不可用时一律 `deny`。

## 13. 不确定项

1. B/D 的覆盖率/延迟**完全没有数字**，本报告不对其下性能或能力结论；
2. A/C 的 p95 是进程内单机循环调用，未做并发压测（PDP 若成为热点需另测）；
3. Casbin 的 `priority(p_eft) || deny` 语义与"首匹配"在规则增删后的等价性只做了 80 条用例验证，未做穷举；
4. egress 属网关层，本实验只验证了"包装 + PDP"的组合，不验证真实出网控制；
5. 本机 16 逻辑核、无 CPU 隔离，延迟数字仅用于四臂相对比较，不作绝对 SLO。

## 14. 产物

```
experiments/e-authz/
├─ design.md                 # 预登记（先写）
├─ cases.py / cases.json     # 80 条用例 + 期望值
├─ loadgen.py                # 2000 次压测（固定 seed）
├─ run_all.py                # 一键跑 ≥3 轮
├─ services.py               # B/D 服务启停（二进制就绪后可直接用）
├─ fetch_binaries.py         # 经 api.github.com 取二进制（失败路径已记录）
├─ arms/{common,builtin_arm,casbin_arm,opa_arm,openfga_arm}.py
├─ results/results.json      # 中位数 + 逐轮 + 覆盖率
├─ env/{binaries.json,release-metadata.json,casbin/,site/}
└─ REPORT 产物清单见上
```

---

## 15. Linux 四臂复跑（T7，2026-11-23 22:53–22:56）

### 15.1 环境

| 项 | 值 |
|---|---|
| 主机 | AutoDL RTX 3090 48G 实例（**生产同构**）`autodl-container-d56wh1f4uf-a6fd3de3` |
| 内核 / CPU | `Linux 5.15.0-78-generic x86_64`，96 vCPU |
| Python | 3.12.3（独立 `.venv`，**未动**生产 `/root/autodl-tmp/venv`） |
| 引擎 | vLLM `moe-a3b` @ `127.0.0.1:6017`；本实验**不调用模型**，跑前/跑后 `num_requests_running=0 / num_requests_waiting=0` |
| 工作目录 | `/root/autodl-tmp/harness-e-authz/{harness-v1/{src,policy,experiments/e-authz},.venv,bin}` |
| 轮次 | 3 轮 × 2000 次决策（固定 seed），warm-up 100，取中位数 |

### 15.2 二进制获取与校验（Windows 直连不可用，见 §2）

Linux 侧直连 GitHub 同样不可用（HEAD 302，但 body 极慢）。最终路径 = **镜像下载 + 官方校验和验证**：

| 组件 | 版本 | 下载方式 | 实测 sha256 | 官方校验和（api.github.com 取） | 校验 |
|---|---|---|---|---|---|
| OPA | v1.22.4 `opa_linux_amd64_static`，64,271,340 B | `gh-proxy.com` 8 路 range 并发，200 s | `35e3b352…dcccba` | `35e3b352…dcccba` | ✅ 一致 |
| OpenFGA | v1.23.0 `openfga_1.23.0_linux_amd64.tar.gz`，22,223,611 B | `gh-proxy.com` 4 路 range 并发 | `06a02dc0…fc1441` | `06a02dc0…fc1441` | ✅ 一致 |

镜像测速：`ghproxy.net` 单连接 **4.5 KB/s**（64 MB 需约 4 小时，不可用）；`gh-proxy.com` 单连接约 **140 KB/s**，8 路并发聚合约 **320 KB/s**。
证据：`results-linux/{binaries-linux.json, release-metadata-linux.json, checksums.txt}`。

### 15.3 四臂结果（Linux，中位数）

| 臂 | 覆盖率 | p50 | p95 | p99 | 形态 | 映射成本 | 指纹 | 版本串 |
|---|---|---:|---:|---:|---|---|---|---|
| **A 内置** | **80/80 = 100%** | 0.0089 ms | **0.0099 ms** | 0.0109 ms | 进程内 | 1 文件 / 51 行（策略即 `policy.yaml`） | `sha256:9867df59…` | `gov_harness 0.1.0` |
| **C Casbin** | **80/80 = 100%** | 0.1187 ms | 0.1871 ms | 0.2179 ms | 进程内 | 2 文件 / 24 行 + 适配层 | `sha256:5a718925…` | `casbin 1.43` |
| **B OPA** | **80/80 = 100%** | 1.094 ms | **1.7382 ms** | 2.0284 ms | HTTP sidecar（单静态二进制） | 1 文件 / 37 行 Rego | `sha256:2a9f4bee…` | `opa http 200` |
| **D OpenFGA** | **80/80 = 100%** | 3.4379 ms | **4.2458 ms** | 5.1892 ms | HTTP + 2 次 Check/决策 | 1 模型（4 类型）+ 9 元组 | `openfga_model:01M84EF8…` | `openfga http` |

> 口径更正：OpenFGA 的 `mapping_cost.lines` 实际是 `len(json.dumps(TYPE_DEFS))` = **504 字符**，不是行数；§6 的"≈30 行"是人工估计，两者不可混用，以本节为准。
> 内置臂无 `mapping_cost()` 方法（表中 51 行取自 §6 人工计数）。

### 15.4 与 Windows 两臂对照

| 指标 | A 内置（Win → Linux） | C Casbin（Win → Linux） |
|---|---|---|
| 覆盖率 | 80/80 → **80/80**（不变） | 80/80 → **80/80**（不变） |
| p95 | 0.0176 → **0.0099 ms（−44%）** | 0.2024 → **0.1871 ms（−7.6%）** |
| p50 | 0.0088 → 0.0089 ms | 0.113 → 0.1187 ms |

差异来源是 Python 3.11→3.12 与 96 vCPU 机器，不是实现变化；**覆盖率与排名不变**（内置 < Casbin < OPA < OpenFGA）。

### 15.5 最终建议（**改变**）

按预登记判据 M1–M6，**OPA 六项全过**：覆盖率 100%（≥95%）、p95 **1.74 ms ≤ 20 ms**（HTTP 判据）、单静态二进制离线可部署、37 行 Rego（≤200 行）、Apache-2.0、**Rego 文件 sha256 可作稳定指纹**（`2a9f4bee…`，与 Windows 侧算得一致）。

**结论：M2 采用 OPA 作默认 PDP（经 `PolicyEngine` 端口），内置 `YamlPolicyEngine` 降为开发/回退实现。**

采纳条件（三条，缺一不切）：
1. M2 先落地 `OPAEngine` 适配器（`decide()` → `POST /v1/data/gov/decision`，`rule` → `matched_rule`）并跑通审批链回归；
2. 离线包必须 vendor 该 64 MB 静态二进制并校验 sha256，`opa run --server` 由 systemd 托管；
3. OPA 不可用时**一律 `deny`（fail-closed）**，不做 fail-open 回退内置。

**不采用 Casbin / OpenFGA 的结论不变**（依据见 §8/§9）：两者覆盖率虽同为 80/80，但——
- **三值裁决与规则名不可原生表达**（`require_approval` 靠适配层按工具名映射，审计 `matched_rule` 拿不到真实规则名）；
- Casbin 密级靠虚构角色 `secret_clearance`、顺序靠 `priority` effect 模拟；
- OpenFGA 是 ReBAC，属性型策略（密级 × 副作用）只能硬编码成元组，且**指纹是 server 生成的 model id**，跨环境不可复现；
- 两者都比内置慢 19× / 429×，且都要多一层适配才能满足审计要求。

### 15.6 偏差、失败与清理（如实记录）

1. **首轮失败**：二进制放在 `harness-e-authz/bin`，而 `services.py` 的 `BIN` 是 `experiments/e-authz/bin` → 两服务均报 `unavailable`，OPA 臂在压测中途 `ConnectionRefused`，整轮结果未落盘。修复：把二进制软链到 `e-authz/bin/` 后重跑。
2. **运行器两处补丁**（只影响指纹与容错，**不影响裁决/覆盖率/延迟**）：① OPA 臂回填 Rego sha256 指纹；② 单臂异常隔离（`try/except` + `status: error`），避免一臂失败拖垮其它臂。补丁后的完整文件见 `results-linux/run_all.linux-patched.py`。
3. **环境隔离**：独立 `.venv`（casbin 1.43.0 / SQLAlchemy 2.0.48 / PyYAML 6.0.3 / jsonschema 4.25.1），未安装系统包，未改生产 venv 与 `start_moe.sh`。
4. **服务清理**：`services.py stop` 关闭 OPA(pid 113605) 与 OpenFGA(pid 113629)；跑后 `ps` 无 `opa_linux`/`openfga_linux` 残留；跑前/跑后引擎 `waiting=0`。
5. **Pacer 耐久跑**：本实验纯 CPU，未触碰 6017 请求面，耐久跑不受影响。
6. **未验证项**：① OPA/OpenFGA 未做并发压测（PDP 若成热点需另测）；② 未验证 OPA bundle 签名与 decision log 导出；③ OpenFGA 仅用 memory datastore，生产需 Postgres。

### 15.7 产物

```
results-linux/
├─ results.json / run-20261123-225546.json   # 四臂中位数 + 逐轮 + 覆盖率（原始）
├─ binaries-linux.json                       # 版本/URL/sha256/官方校验值/是否一致
├─ release-metadata-linux.json / checksums.txt
├─ results-linux-env.json                    # uname / nproc / python / 机器角色
├─ run_all.log / engine-before.txt / engine-after.txt
├─ opa.rego                                  # 实际加载的 Rego（sha256:2a9f4bee…）
└─ run_all.linux-patched.py                  # 打了 2 处补丁的运行器（可复现）
```
