# 对比实验 E：授权决策引擎四臂对照（预登记）

> 任务：T6 = 对比实验 E｜依据：`00-选型调研.md` §5 第 2 行、§8；`02-缺口与工程项.md` §E/§F
> **本文件先写后跑**：判据在跑之前冻结，跑完只填结果，不改判据。

## 1. 假设

M1 的 `PolicyEngine` 端口可以用四臂任一实现；选型取决于**覆盖率、延迟、离线可部署性、映射成本、许可与指纹能力**，而不是"库 vs 服务"的直觉。

## 2. 四臂

| 臂 | 实现 | 形态 | 版本来源 |
|---|---|---|---|
| A | M1 内置 `YamlPolicyEngine`（`harness-v1/policy/policy.yaml`） | 进程内 | 本仓库 |
| B | OPA `opa run --server` + Rego `else` 链 | HTTP sidecar | 官方二进制（MIT） |
| C | Casbin（PyCasbin 1.43.0，`priority(p_eft) \|\| deny`） | 进程内 | PyPI（Apache-2.0） |
| D | OpenFGA（memory datastore，ReBAC） | HTTP sidecar | 官方二进制（Apache-2.0） |

## 3. 统一输入

`cases.json`（由 `cases.py` 生成，期望值按 `policy.yaml` 语义**独立推导**）：

- 3 类：核心矩阵（4 角色 × 5 工具 × 3 密级 = 60）、sensitive 非阻断（10）、多角色组合（4）、租户无规则（2）、egress 包装层（4）；
- 共 **80 条**；`egress` 为网关层前置检查，四臂共用 `common.egress_denial()`，保证同一口径；
- 压测：2000 次决策，固定 seed `20261123`，三轮取中位数。

## 4. 指标与预登记判据

| # | 指标 | 判据（跑前冻结） |
|---|---|---|
| M1 | 覆盖率 | 四臂均须 **≥ 95%**；任何臂 < 95% 记 FAIL 并逐条列出错误用例 |
| M2 | 延迟 p95 | 进程内臂 ≤ **5 ms**；HTTP 臂 ≤ **20 ms**（并注明多一次网络跳数） |
| M3 | 离线可部署 | 需要 JVM / Docker / 外部数据库 = FAIL；单二进制或纯 wheel 可 vendor = PASS |
| M4 | 映射成本 | 文件数 + 行数 + 维护性主观分（1–5）；≤ 200 行为 PASS（超过不直接淘汰，记成本） |
| M5 | 许可证 | 必须 MIT / Apache-2.0 / BSD / PostgreSQL；AGPL/SSPL/BSL/ELv2 = FAIL |
| M6 | 指纹能力 | 能产出稳定 `policy_fingerprint`（OPA bundle digest / Casbin model hash / OpenFGA model id / 内置 doc hash） |

## 5. 公平性

- 同机、同一用例集、同一压测种子；warm-up 100 次后再计时；
- 进程内与 HTTP **分开判定**（M2 两档阈值），不得把"库 vs sidecar"的差额说成"引擎快慢"；
- 三轮取中位数；记录机器负载与每轮原始分位值（`results/`）。

## 6. 判定与产出

- 四臂 × 六指标一张表 + 逐条 PASS/FAIL；
- **唯一建议**：保留内置 / 采用 OPA / 采用 Casbin / 采用 OpenFGA，附迁移路径（端口适配器、指纹取法）；
- 对**未采用**的 ≥5,000★ 候选（OPA 12,508★、Casbin 20,509★）逐条写清"为什么它不满足全部能力"。

## 7. 环境约束（本次实际）

- 机器直连 `github.com` / `raw.githubusercontent.com` / `openpolicyagent.org` **超时**；`api.github.com`、PyPI、npm registry 可达。
- 因此二进制只能经 **api.github.com 的 release asset 接口**取（受 60 次/小时配额）；若取不到，B/D 臂记 **unavailable（未能验证）**，不得用假数据补齐。
- 本实验不需要 GPU；不触碰 6017 与 Pacer 耐久跑。
