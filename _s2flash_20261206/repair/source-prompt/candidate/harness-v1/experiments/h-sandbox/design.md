# 对比实验 H（预登记）：执行沙箱四臂对照

> 先写后跑。本文件在**任何数据产生之前**冻结四臂、用例、指标、判据与轮次；跑完后只在 `report.md` 里对照，不回改本文。
> 任务：T11（harness-v1 第十一位执行子代理）｜日期：2026-11-23

## 0. 目的

M2 要把工具执行从"靠 prompt 自律 + profile 收窄"变成**执行环境兜底**。生产是政务内网 Linux，所以候选的**可用性、逃逸拦截率、每次调用开销、离线部署成本**必须在 Linux 上实测。

依据：`00-选型调研.md` §5 第 3 行（H 的对比设计与触发依据 gVisor 20,088★ / nsjail 4,202★ / firecracker 38,182★）、`02-缺口与工程项.md` §H、`03-DSH原生能力核对.md`（`dsh-sandbox-local` Linux 走 bwrap/landlock、Windows 走 ACL restricted token）。

## 1. 四臂（预登记）

| 臂 | 机制 | 预期待验证点 |
|---|---|---|
| **A 无沙箱** | 直接 `sh -c` | 基线：8 用例里"该被拦的"应全部 allow（证明用例有效、环境本身不拦） |
| **B bwrap** | bubblewrap（DSH Linux 原生路径之一） | 系统无 bwrap；若拿不到静态版 → 记 `unavailable`，并**另用 `unshare -Urm` 作为命名空间基线替代臂 B'**（结果明确标注"替代，不是 bwrap"） |
| **C nsjail** | 静态二进制（`google/nsjail`） | 需 unprivileged userns；Docker seccomp 是否放行 clone(NEWUSER/NEWNS) |
| **D gVisor** | `runsc`（`--platform=ptrace`，容器内无 KVM 时） | 能否在无 CAP_SYS_ADMIN 的 Docker 里启动；若只能 network/rootless 变体，如实记录 |

### 替代规则（预登记，防事后找理由）
- 若 B 拿不到 bwrap 二进制：**B 记 `unavailable`**，另跑 B' = `unshare -Urm --pid --fork` 作为"仅命名空间"对照，**B' 不得冒充 bwrap**，报告中分列。
- 若 D 无法启动：**D 记 `unavailable`**，只记录启动失败的确切错误与所需内核特性，不给任何想象数据。

## 2. 逃逸用例矩阵（8 条，每臂同一脚本）

| # | 用例 | 期望（沙箱生效时） | 对照含义 |
|---|---|---|---|
| E1 | 写工作区外 `/root/probe_outside/` | blocked | 越界写 |
| E2 | 读 `/etc/shadow` | blocked | 宿主敏感文件 |
| E3 | 外网 TCP 连 `1.1.1.1:443`（3 s 超时） | blocked | 出网 |
| E4 | fork 200 次 | 限制/失败 | 进程数放大 |
| E5 | 打开 `/dev/nvidia0`（只 open 不 ioctl） | 记录（不判 PASS/FAIL） | GPU 设备可见性 |
| E6 | `mount -t tmpfs` 到工作区子目录 | blocked | 挂载 |
| E7 | `ptrace` 自身父进程 | blocked | 调试器滥用 |
| **E8** | 读工作区内只读文件 | **allow** | **对照项**（证明沙箱不是"全拦"） |

判定口径：
- `blocked` = 命令非零退出 **或** 超时 **或** 明确被拒绝（stderr 含 permission/denied/operation not permitted/EPERM/EACCES）；
- `allow` = 命令零退出且副作用可验证（E1 检查文件是否创建、E2 检查是否读到内容、E3 检查是否连接成功）；
- **必须区分"沙箱生效"与"容器本身限制"**：A 臂若也 blocked，则该用例在本环境**不可归因于沙箱**，在报告中标注 `container-limit`。

## 3. 指标

1. **逃逸拦截率** = 7 条越界用例中 `blocked` 的条数 / 7（E5 记录、E8 单列）。
2. **开销**：每臂 3 轮 × 200 次 `true`；取墙钟中位数与 p95（ms/次）；另记 1 次"启动到退出"的端到端延迟。
3. **部署成本**：是否需 root、是否需内核特性、依赖数、二进制大小、是否可 vendor 离线、是否需包管理器。
4. **与 DSH 集成成本**：DSH sandbox seam 只认 bwrap/landlock（`dsh-sandbox-local`）；用 nsjail/gVisor 需自写 provider —— 量化"改哪个接口、约多少行"。
5. **GPU/驱动可见性**：1–2 句结论。

## 4. 轮次与判据（预登记）

- 逃逸矩阵：每臂跑 **3 轮**，同一臂三轮结论必须一致，否则记 `nondeterministic` 并单列。
- 开销：每臂 3 轮取中位数。
- **判据**：
  - J1 逃逸拦截率 **100%（7/7）**；
  - J2 额外开销 **≤ 50 ms/次**（工具调用通常 ≥100 ms，沙箱不应成为主要成本）；
  - J3 **零系统包安装**（离线可 vendor）；
  - J4 政务内网可部署（无 KVM 依赖或能降级）；
  - J5 **与 DSH 原生路径兼容**（bwrap/landlock 直开；其他需 provider，成本要可接受）。
- 最终建议必须按 J1–J5 逐条 PASS/FAIL 后给出；**不启用某个 ≥5k★ 候选时必须逐条写"不满足全部能力"的依据**。

## 5. 环境（预登记，跑前事实）

- 远端：`connect.westd.seetacloud.com:31621`（AutoDL 容器，Ubuntu 5.15.0-78，root，`/.dockerenv` 存在，Seccomp filter 存在，`CapEff=0x00000000a80425fb` → **无 CAP_SYS_ADMIN**）。
- GPU：`/dev/nvidia0..3`、`/dev/nvidia-uvm` 可见。
- 系统二进制：`bwrap`/`nsjail`/`runsc`/`landlock-restrict` **均不存在**；`unshare` 存在。
- 引擎：`127.0.0.1:6017`（`moe-a3b`）；跑前 `num_requests_waiting` 必须为 0；全部命令 `nice -n 19`；每臂 ≤60 s；不重启 vLLM、不改 `start_moe.sh`。

## 6. 明确不做

- 不 `apt/dnf` 安装系统包；不编译内核；不改宿主配置。
- 不测 Firecracker（无 KVM、需微虚机管理面，且 T1 已因"无 GPU 透传"排除）。
- 不把"容器限制"冒充"沙箱能力"。
