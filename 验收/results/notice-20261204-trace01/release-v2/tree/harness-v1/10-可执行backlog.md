# 10-可执行 Backlog

> 用途：主代理按本表派工，子代理按卡执行。**每张卡都是一份可直接展开为任务书的单元**。
> 执行规则（来自用户）：子代理先调研开源社区与 DSH 插件 → 完全匹配才采用 → 否则自研；未采用高 stars 开源时须多次对比实验并汇报；主代理验收通过后才开下一张卡。

---

## 1. 派工模板

每张卡展开为子代理任务书时，必须包含：

1. **卡号 + 名称 + 里程碑 + 子系统 id**（与 [02](./02-缺口与工程项.md) 对齐）；
2. **输入**：要读的文件（本目录相关文档 + 相关实验条目编号）；
3. **输出**：文件路径清单（精确到文件名）；
4. **硬约束**：不得修改的路径（pacer/entry/tasks/profile/既有评测与合规资产/experiment-log.md 由主代理自己写）；
5. **验收命令**：必须是可执行命令与期望输出；
6. **汇报格式**：交付物清单、自检结果、与既有结论冲突项、最可能被打回的三点。

---

## 2. 任务卡总表

| ID | 名称 | 阶段 | 子系统 | 输入 | 输出 | 依赖 | 验收 | 估时 |
|---|---|---|---|---|---|---|---|---|
| **T-01** | M1 控制面最小闭环 | M1 | **B/F/G/J/K/L/O** | [04](./04-架构与控制面设计.md) §3 契约、[05](./05-评测与指标体系.md) §2.2 指标、[07](./07-训练支撑与数据飞轮.md) §1 schema | `src/gov_harness/{models,policy,audit,state,journal,gateway,registry,fact,metrics,trajectory,cli}.py`、`policy/policy.yaml`、`tests/`、`scripts/demo_m1.py` | — | `pytest -q` ≥60 绿；demo 五路径；崩溃重放 dup=0；写工具缺键注册失败；轨迹 schema 合法 | 3–4 人日 |
| **T-02** | Loop hooks spike（03 四问之①②④） | M2 | **A** | [03](./03-DSH原生能力核对.md) §2 | `spike/loop-hooks/{report.md,run_spike.py,evidence/}` | T-01（None 亦可先做） | 3 项 PASS/FAIL + 降级结论；事件流字段覆盖矩阵 | 0.5–1 人日 |
| **T-03** | 审批 answerer spike（03 四问之①） | M2 | **F** | [03](./03-DSH原生能力核对.md) §2 问题①② | `spike/approval/{report.md,answerer/}` | T-01 | 能收到审批请求并拿到 tool/args/session；三路径演示 | 1–2 人日 |
| **T-04** | 身份与 PDP（Keycloak + OPA） | M2 | **E/F** | [02](./02-缺口与工程项.md) §E/§F | `authz/identity.py`、`opa/`（Rego + 测试）、部署脚本、`tests/test_identity.py` | T-01、T-07 结论 | `opa test` 全绿；20 策略用例覆盖；身份注入 session | 2–3 人日 |
| **T-05** | 沙箱与出网落地 | M2 | **H** | [02](./02-缺口与工程项.md) §H、T-08 结论 | `sandbox/egress.py`、`sandbox/escape_cases/`、Linux 部署脚本、`tests/test_egress.py` | T-01、T-08 结论 | 5 逃逸用例全 deny；egress 越界 deny | 2–3 人日 |
| **T-06** | 工具供应链准入 | M2 | **I** | [02](./02-缺口与工程项.md) §I | `supply/metadata.py`、`allowlist.yaml`、`tests/test_supply.py` | T-01 | 清单漂移 `drift=0`；未授权 server 拒绝启动 | 1–2 人日 |
| **T-07** | 对比实验 E（OPA/Casbin/OpenFGA） | M2 前 | **E** | [00-选型调研.md](./00-选型调研.md) §5 | `experiments/e-authz/{design.md,data/}`, 汇报 | T-01 | 3 臂 ×3 轮；用例覆盖率/p95/离线依赖；**汇报用户** | 1–2 人日 |
| **T-08** | 对比实验 H（bwrap/nsjail/gVisor） | M2 前 | **H** | 同上 | `experiments/h-sandbox/` | GPU（透传用例） | 5 逃逸用例 + 延迟 + GPU 可用性；**汇报用户** | 1–2 人日 |
| **T-09** | 对比实验 J（自研 verify / DBOS / Temporal） | M3 前 | **J** | 同上 | `experiments/j-fact/` | GPU、引擎 6017 | 重复副作用率/漏检率/侵入行数；**汇报用户** | 2 人日 |
| **T-10** | 对比实验 K（DBOS/Temporal/自研 journal） | M3 前 | **K** | 同上 | `experiments/k-durable/` | GPU | 恢复时间/重复率/依赖数；**汇报用户** | 2 人日 |
| **T-11** | 对比实验 M（inspect_ai/DeepEval/自研） | M4 前 | **M** | 同上 | `experiments/m-eval/` | GPU、eval-v1 + agent-eval-v1 | kappa/离线性/CI 成本/轨迹扩展；**汇报用户** | 2 人日 |
| **T-12** | 对比实验 C（DSH+自研 / Mem0 / Graphiti） | M5 前 | **C** | 同上 | `experiments/c-memory/` | GPU | 召回/一致性/token/探针通过率；**汇报用户** | 2 人日 |
| **T-13** | 对比实验 N（Jaeger/Langfuse core/自研） | M6 前 | **N** | 同上 | `experiments/n-obs/` | GPU | 链路完整率/开销/离线依赖；**汇报用户** | 1–2 人日 |
| **T-14** | 耐久执行硬化 | M3 | **K/J** | T-01、T-09/T-10 结论 | `state/journal.py` 强化、`state/compensate.py`、`tests/test_recovery.py` | T-01 | 三类故障注入；补偿留痕；死信可重放 | 2–3 人日 |
| **T-15** | 故障注入与演练 | M3 | **K** | T-14 | `scripts/inject_fault.py`、`ops/drill-*.md` | T-14 | 演练记录 + 恢复一致性报告 | 1–2 人日 |
| **T-16** | 评测门禁与棘轮 | M4 | **M** | [05](./05-评测与指标体系.md)、T-11 结论 | `eval/gate.py`、`eval/trajectory_metrics.py`、`eval/regressions/`（≥10）、`eval/redteam/`（≥30）、`tests/test_eval_gate.py` | T-01、GPU | 三层一键跑；κ≥0.7；回归/红队数量达标 | 3–4 人日 |
| **T-17** | 上下文装配收编 | M5 | **C** | [02](./02-缺口与工程项.md) §C、T-12 结论 | `context/assembler.py`、`context/compactor.py`、`context/memory.py`、`probes/`、`tests/test_assembler.py` | T-16（评分口径） | 分节账目；五要素压缩；探针进 gate | 3–4 人日 |
| **T-18** | 对外 API 契约实现 | M6 | **P** | [08](./08-对外API与多模型适配.md) | `api/openapi.yaml`、`api/app.py`、`tests/test_api.py`、`scripts/api_smoke.py` | T-01、T-04 | 契约测试；SSE 续传；409 幂等；202 审批 | 3–4 人日 |
| **T-19** | 多模型路由与 fallback | M6 | **P** | [08](./08-对外API与多模型适配.md) §5 | `routing.py`、`models.yaml`、`scenarios.yaml`、`scripts/failover_drill.py` | T-18 | 60s 切换；无静默降密级；指纹进 meta | 2–3 人日 |
| **T-20** | 可观测与成本 | M6 | **N** | [02](./02-缺口与工程项.md) §N、T-13 结论 | `obs/metrics.py`、`obs/trace.py`、Collector 配置、`scripts/trace_tree.py` | T-18 | span 树贯通；预算熔断；PII 脱敏采样 | 2–3 人日 |
| **T-21** | 训练支撑与飞轮 | M7 | **O** | [07](./07-训练支撑与数据飞轮.md) | `training/rollout.py`、`training/flywheel.py`、脱敏报告 | T-16 | rollout dry-run；候选集生成；脱敏统计 | 3–4 人日 |
| **T-22** | 离线部署与运维 | M7 | **P/L** | [08](./08-对外API与多模型适配.md) §6、[09](./09-路线图与验收.md) R4 | `deploy/offline/`、`ops/runbook.md`、演练记录 | T-18、T-19 | 断网可跑；回滚 ≤5 分钟 | 3–5 人日 |
| **T-23** | Multi-Agent 放开前置门禁设计 | 评审后 | **D** | [02](./02-缺口与工程项.md) §D | `doc/design/d-gating.md`、`scripts/check_gating.py` | T-04/T-05/T-06 | 门禁四项可模拟拦截 | 0.5 人日 |

> 16 个子系统 id 覆盖：**A**(T-02) **B**(T-01) **C**(T-12/T-17) **D**(T-23) **E**(T-04/T-07) **F**(T-01/T-03/T-04) **G**(T-01) **H**(T-05/T-08) **I**(T-06) **J**(T-01/T-09/T-14) **K**(T-01/T-10/T-14/T-15) **L**(T-01/T-22) **M**(T-11/T-16) **N**(T-13/T-20) **O**(T-01/T-21) **P**(T-18/T-19/T-22)。

---

## 3. 立即可派的三张卡（完整展开）

### T-01 M1 控制面最小闭环

- **阶段**：M1；**子系统**：B/F/G/J/K/L/O
- **输入**（必须读）：[04](./04-架构与控制面设计.md) §3（五份契约）、[05](./05-评测与指标体系.md) §2.2（轨迹指标）、[07](./07-训练支撑与数据飞轮.md) §1（`TrajectoryRecord`）、[02](./02-缺口与工程项.md) §B/§F/§G/§J/§K/§L
- **输出**：
  ```text
  harness-v1/
  ├─ policy/policy.yaml
  ├─ src/gov_harness/{__init__,models,policy,audit,state,journal,gateway,registry,fact,metrics,trajectory,cli}.py
  ├─ tests/test_{policy,audit,state,gateway,recovery,metrics,trajectory}.py
  └─ scripts/demo_m1.py
  ```
- **必须实现的硬约束**（缺一即打回）：
  1. 六步管线顺序固定，任一拒绝**先落审计再返回**；
  2. 写类工具无 `idempotency_key` → 注册失败；
  3. `network` 未声明/越策略 → `deny(egress)`；
  4. `verify()` 失败 → 任务 `blocked` + 审计 `verify.failed`；
  5. 审批超时 → `expired` + `blocked`；
  6. 同 key 异 args → 冲突报错；
  7. 审计 hash 链 `verify_chain()` 可检出篡改并给出首个断点；
  8. 每条工具调用产出 1 条 `TrajectoryRecord`。
- **验收命令**：
  ```bash
  python -m pytest harness-v1/tests -q                      # ≥60 用例全绿
  python harness-v1/scripts/demo_m1.py                      # allow/deny/approve/verify_fail/egress 五路径
  python harness-v1/scripts/demo_m1.py --case replay        # 崩溃重放，dup=0
  ```
- **边界**：不联网、不启端口、不碰 pacer/entry/tasks/profile/eval/compliance；纯本地库。
- **估时**：3–4 人日。

### T-02 Loop hooks spike

- **阶段**：M2；**子系统**：A
- **输入**：[03](./03-DSH原生能力核对.md) §2（问题①②④）、[headless-cordis.patch.yml](C:/Users/ASUS/Desktop/workspace/runs/h0-20261117/profile/headless-cordis.patch.yml)、一份既有 `*-events.jsonl`
- **输出**：`spike/loop-hooks/report.md`（三项判定 + 降级方案）、`spike/loop-hooks/run_spike.py`、`spike/loop-hooks/evidence/`
- **验收命令**：`python harness-v1/spike/loop-hooks/run_spike.py --assert`（3 项 PASS/FAIL，FAIL 必须附降级结论）
- **边界**：只读实验现场；用隔离 `DSH_HOME`（`runs/h0-20261117/dsh-home`）；不改 profile 原文件（复制后再改）。
- **估时**：0.5–1 人日。

### T-03 审批 answerer spike

- **阶段**：M2；**子系统**：F
- **输入**：[03](./03-DSH原生能力核对.md) §2 问题①②、`dsh-user-approval` 包 README 与 `lib/`
- **输出**：`spike/approval/report.md`、`spike/approval/answerer/`（最小插件）、`spike/approval/evidence/`
- **验收命令**：`python harness-v1/spike/approval/run_spike.py --assert`（能收到请求 + 拿到 tool/args/session；批/拒/超时三路径）
- **边界**：隔离 home；不装到生产 profile；不改 pacer。
- **估时**：1–2 人日。

---

## 4. 排期与并行度

| 窗口 | 串行主线 | 可并行 |
|---|---|---|
| W1 | T-01（M1） | — |
| W2 | T-02 → T-03（spike，均为只读实验） | T-07（对比实验 E，不需 GPU） |
| W3 | T-04 / T-05 / T-06（M2 落地） | T-08（对比实验 H，需 GPU，须错峰） |
| W4 | T-14 / T-15（M3） | T-09 / T-10（对比实验 J/K，需 GPU） |
| W5 | T-16（M4） | T-11（对比实验 M，需 GPU） |
| W6 | T-17（M5） | T-12（对比实验 C，需 GPU） |
| W7 | T-18 / T-19（M6） | T-13（对比实验 N，需 GPU） |
| W8 | T-20 / T-21 / T-22（M6–M7） | T-23（D 门禁设计） |

**并行约束**

1. 同一时间**只跑一个 GPU 实验**，且必须查 `engine_ok`（Pacer 耐久跑在跑，见 [09](./09-路线图与验收.md) R8）；
2. 对比实验与主线可并行，但**对比实验结论出来前，对应子系统不得定稿**；
3. 任何卡完成都必须回写实验日志（E134 起），主代理验收后才开下一张。

---

## 5. 每张卡的通用验收清单（主代理用）

1. 交付物存在、非空、路径与卡一致；
2. 验收命令可跑通，输出与期望一致（**主代理必须亲自复跑**）；
3. 未越界修改（pacer/entry/tasks/profile/eval/compliance 的 mtime 检查）；
4. 与 [00-选型调研.md](./00-选型调研.md) 的判定不冲突；有偏离则必须显式说明并给出理由；
5. 汇报里"最可能被打回的三点"是否诚实；
6. 是否引入了未取数的 ★ / 许可 / 性能数字（禁止）。

---

## 6. 进度回填（2026-11-24，主代理维护）

> 依据：`experiment-log.md` E135–E158。状态：✅ 完成｜◐ 部分完成（列缺口）｜⬜ 未开始。

| 卡 | 状态 | 证据（E） | 缺口 / 说明 |
|---|---|---|---|
| T-01 M1 控制面 | ✅ | E135、E146 | 170→397 用例；ID 持久化缺陷已修 |
| T-02 Loop hooks spike | ✅ | E137 | hooks 桥在本版不可用；真实拦截点是 `tools/pre-execute` |
| T-03 审批 answerer spike | ✅ | E136 | 四问有事件级证据；`unavailable` fail-closed |
| T-04 身份与 PDP | ◐ | E138、E139 | OPA 适配器 + 80/80 parity 完成；**Keycloak/身份注入未做**；OPA 按用户裁决不设默认 |
| T-05 沙箱与出网 | ◐ | E142 | 对比完成、结论=DSH 原生 landlock；**生产 profile 沙箱/egress 实际开启未做**（内网复测 bwrap/KVM） |
| T-06 工具供应链 | ◐ | E143 | MCP allowlist 静态断言=1 已有；**签名/漂移告警未做** |
| T-07 对比实验 E | ✅ | E138 | OPA/Casbin/OpenFGA/内置 四臂 |
| T-08 对比实验 H | ✅ | E142 | 容器限制三臂不可用；Landlock 可归因拦截 3/7 |
| T-09 对比实验 J | ✅ | E145 | verify 开 100% 检出 / 0 误报 |
| T-10 对比实验 K | ✅ | E145 | 自研 journal 最优；Temporal 不采用 |
| T-11 对比实验 M | ✅ | E147 | inspect_ai 覆盖 7/9；promptfoo 90.9% 一致率实证 |
| T-12 对比实验 C | ⬜ | — | **未做**（Mem0/Graphiti 需联网装依赖；记忆治理因此未启动） |
| T-13 对比实验 N | ✅ | E156 | **DSH OTel 只产 logs 不产 spans**；trace 自研 |
| T-14 耐久执行硬化 | ✅ | E152 | 补偿 `compensate` + 死信第 9 表 + 四路径实测 |
| T-15 故障注入与演练 | ✅ | E152 | F1/F2/F3 三类 |
| T-16 评测门禁与棘轮 | ✅ | E148–E150 | 14 回归 + 34 红队 + SLO + 36/36 交叉校验 |
| T-17 上下文装配 | ◐ | E151 | assembler/compactor/sticky 完成；**`context/memory.py` 未做**（依赖 T-12） |
| T-18 对外 API | ✅ | E153、E154 | 12 path；一调用一行；SSE/cancel/审批队列 |
| T-19 多模型 fallback | ✅ | E155 | 密级不回退；备用模型默认关闭（无第二台 vLLM） |
| T-20 可观测与成本 | ◐ | E156、E157 | trace 树 + 耗时 p50/p95 完成；**预算熔断/PII 采样未做** |
| T-21 训练支撑与飞轮 | ✅ | E157 | SFT/偏好对/脱敏/回放/飞轮接口 |
| T-22 离线部署与运维 | ◐ | 见 E158 | Windows 离线包 232 校验和通过；**Linux 包与 Linux 实跑待补** |
| T-23 Multi-Agent 门禁 | ⬜ | — | 未做（评审后） |

### 6.1 仍需人工/外部条件的三项

1. **judge 人工校准**：`eval/calibrate.py` 已就绪，需 **50 条双标**填 `eval/calibration/labels-template.csv`（κ≥0.7 才生效）；
2. **真实延迟数据**：`eval/slo.py` 已就绪，但仓库里没有带 `latency_ms` 的真实预测集，系统层一律 `applicable=false`；
3. **第二台 vLLM**：`models.yaml` 的备用模型默认关闭（指同一端点是假高可用）；第二台就绪后改 `base_url` + `enabled: true` 即生效。

### 6.2 已登记的技术债（非阻塞）

- `policy/tools.yaml` 是第二工具事实源（M3 收敛为单一源）；
- MCP 多租户身份注入未落地（T4 Q3：MCP env 会被清洗）；
- `pre_approved` 未校验审批人角色（角色在 API 层）；
- SSE 为快照式、无长连接尾随；
- 补偿动作不经 L1/L2 策略（进程内确定性 undo）。

### 6.3 最终状态（2026-11-24 04:10 复核）

> §6 之后又完成了 T30–T37（E161–E167）。**T-01…T-23 全部走完一轮**，状态更新如下：

| 卡 | 最终 | 后续证据 | 剩余缺口 |
|---|---|---|---|
| T-04 身份与 PDP | ◐ | E138/E139（OPA）、E166+E167（HS256 身份适配器） | **Keycloak/OIDC 未实现**（需 RS256/JWKS → vendor `cryptography` 或内网身份代理）；`dept` 未参与授权 |
| T-05 沙箱与出网 | ◐ | E142（对比）、E166（L1 egress 强制 + 沙箱模板 + 8 节 checklist） | **模板未在目标主机实跑**；egress 是参数级启发式、非网络隔离；需 cgroup pids / egress 代理 |
| T-06 工具供应链 | ✅ | E161（allowlist + 脚本/命令/args/描述四类漂移 + 启动闸门） | 静态解析只支持一种 `@mcp.tool` 写法（其他写法显式报错） |
| T-12 对比实验 C | ✅ | E159（四臂） | 合成数据；Mem0 仅两种模式抽样；Graphiti 不可用 |
| T-17 上下文装配 | ✅ | E151（sticky）、E160（`context/memory.py` + REG-015） | 真实 embedding 适配器未接入（端口已留） |
| T-20 可观测与成本 | ✅ | E156（trace）、E157（耗时）、E162（成本/预算/PII/采样 CLI） | 成本维度恒 0（无单价）；采样为确定性而非统计抽样 |
| T-22 离线部署 | ✅ | E158/E165/E167（三套包、双平台 7/7、provenance） | `linux-cp311` 未实装；systemd 未实跑 |
| T-23 Multi-Agent 门禁 | ✅（设计+检查） | E163（6 威胁 + 4 门禁 + 检查器） | G1/G3 仍是声明项，放开前必须实现 `root_task_id` 汇总与子代理工具集约束 |

**仍需人工/外部条件的 4 项**：① judge 50 条双标校准（κ≥0.7）；② 目标政务内网主机跑 `sandbox/target-host-checklist.md`；③ 第二台 vLLM（备模型 `enabled:true`）；④ Keycloak/OIDC（或内网身份代理）。

**已知质量问题（非 harness 缺陷）**：真实模型评测两轮均 **gate FAIL** —— 审校高风险漏检（`pf-004`）、proofread 通过率 0.6364；延迟达标（p95 2.26 s ≤ 3.4 s）。

### 6.4 收口（2026-11-24 04:40，`m7-release-1`）

- **backlog T-01…T-23 全部执行完毕**（E132–E171，共 36 条日志）；三套离线包 `checksums 337/337 OK ×3`、`tree_consistent=true`、**Windows + Linux cp311 + cp312 全 7/7 装验**。
- 开发仓：`pytest 609 passed`、Node `76/18/8`、回归 `15/15`、红队 `34/34`、交叉校验 `36/36`。
- 对比实验收口：E（授权，OPA 不设默认）、H（沙箱，环境受限→DSH landlock）、K/J（自研 journal + verify 默认开）、M（门禁自研，promptfoo 90.9% 一致实证）、N（DSH OTel 只产 logs→trace 自研）、C（自研+embedding，Mem0/Graphiti 不采用）。
- **移交后需外部条件完成的 5 项**（非计划缺口）：
  1. judge 50 条双标校准（`eval/calibrate.py` 已就绪，现为 `pending_human_labels`）；
  2. 目标政务内网主机跑 `sandbox/target-host-checklist.md`（userns/landlock/KVM/cgroup pids/egress 代理）；
  3. systemd 单元在真实 systemd 环境实跑（容器无 systemd）；
  4. 第二台 vLLM 后把 `api/models.yaml` 备模型 `enabled:true`；
  5. Keycloak/OIDC（RS256/JWKS）——需 vendor `cryptography` 或内网身份代理。
- **已知质量问题（非 harness）**：真实模型评测两轮 gate FAIL —— 审校高风险漏检（`pf-004`）、proofread 通过率 0.6364；延迟达标（p95 2.26 s ≤ 3.4 s）。

### 6.5 扩展（非原计划卡）：T42 控制面接入 DSH（E172）

- 目的：让 DSH 写工具经过 `gov_harness.Gateway` 七步流水线，使 journal/幂等/receipt/轨迹/补偿在 DSH 路径可见。
- 交付：`controlplane/**`、`spike/m2-gw/**`、`tests/test_controlplane_server.py`（19 例）。
- 验收：`pytest 628`、DSH 3081 界面单次 `start_batch` 返回 `receipt/journal_seq` 且与 journal digest 一致、重复调用 `dedup_hit=true` 副作用不重复、崩溃恢复不重复副作用、`verify.failed` 审计带 `reason/pending_docs`。
- 语义边界：MCP 不带 DSH `callId` → 非严格"一调用一行"；审批不在网关重做；只读工具不透传 journal。
