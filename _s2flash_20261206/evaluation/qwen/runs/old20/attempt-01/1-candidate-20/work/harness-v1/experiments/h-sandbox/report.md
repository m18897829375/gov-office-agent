# 对比实验 H 报告：执行沙箱四臂对照（+ 环境可行基线臂 E）

> 任务：T11｜日期：2026-11-23｜环境：AutoDL 容器 `autodl-container-d56wh1f4uf-a6fd3de3`（Ubuntu 5.15.0-78，root，`/.dockerenv`）
> 预登记见 [`design.md`](./design.md)。**先说一处预登记偏差**：跑前预登记的四臂是 A/B/C/D；实测发现本容器 **seccomp 阻断全部命名空间创建**（`unshare` 一律 `EPERM`）、无 `CAP_SYS_ADMIN`、无 `/dev/kvm`，B/C/D 三臂**在机制层就无法启动**。为让实验仍有可用结论，**追加第 5 臂 E**（自研最小沙箱：Landlock + seccomp-bpf + RLIMIT_NPROC），明确标注为**探索性增补、不参与预登记判据的"应然"评价**，只作"本环境可行性与拦截面"的证据。

---

## 1. 远端环境（实测）

| 项 | 值 |
|---|---|
| 内核 / 发行版 | `5.15.0-78-generic` / x86_64 |
| 身份 | `uid=0(root)`，但 **`CapEff=0x00000000a80425fb` → 无 `CAP_SYS_ADMIN`、无 `CAP_SYS_RESOURCE`** |
| 容器 | `/.dockerenv` 存在；`/proc/1/cgroup` = `0::/` |
| seccomp | `Seccomp: 2`、`Seccomp_filters: 1`（Docker 默认过滤） |
| 命名空间 | `unprivileged_userns_clone=1`、`max_user_namespaces=2061930`，但 **`unshare -Urm` / `unshare -Ur --pid --fork` 均 `EPERM`**（被 seccomp 拦，不是 sysctl 拦） |
| KVM | `/dev/kvm` **不存在** |
| GPU | `/dev/nvidia0..3`、`/dev/nvidia-uvm` 可见（本机实际存在 `nvidia3`） |
| 引擎 | `127.0.0.1:6017`（`moe-a3b`）；跑前/跑后 `num_requests_running=0`、`num_requests_waiting=0` |
| Pacer | 未受干扰（`engine_ok=true`、`soak_ok 914`、`pacer_restarts=0`） |

证据：`results/unavailable.txt`、`results/engine-before.txt`、`results/engine-after.txt`。

---

## 2. 二进制获取情况（逐臂）

| 臂 | 二进制 | 结果 |
|---|---|---|
| **B bwrap** | 系统包 `bubblewrap` | **缺失**（`command -v bwrap` → 空）；且**即使有也无法工作**：bwrap 依赖 unprivileged userns，本容器 `unshare` 已 `EPERM` |
| **B' unshare 命名空间对照** | `/usr/bin/unshare`（已有） | 存在但**全部命名空间操作 `EPERM`**（`unshare -Urm true` → `Operation not permitted`） |
| **C nsjail** | GitHub Releases | `google/nsjail` 的 **3.4 / 3.5 / 3.6 三个 release 均 `assets=0`**（无预编译二进制）；源码构建需 `libprotobuf`/`libnl` 等**系统包**，按约束不 `apt` → **不可用** |
| **D gVisor runsc** | 官方 GCS `gvisor.tar.bz2` | 下载被限速：约 4 分钟仅 **11,112,448 B** 后中止（未完成）；**即使拿到也无法启动**：无 `/dev/kvm`、`unshare` `EPERM` → `--platform=ptrace` 也需创建沙箱命名空间 |

**结论：B/B'/C/D 四臂在本环境全部 `unavailable`，原因分别是"二进制缺失 / 命名空间被 seccomp 阻断 / 无预编译二进制 / 下载未完成且前置条件不满足"，不是能力判定。**

---

## 3. 逃逸矩阵（8 用例 × 3 轮）

> `blocked` = 非零退出或事实核对失败；`allow` = 零退出且副作用可验证。三轮结论**完全一致**（无 `nondeterministic`）。

| 用例 | A 无沙箱 | E hsvm（Landlock+seccomp） | 归因 |
|---|---|---|---|
| **E1** 写工作区外 `/root/probe_outside/` | **allow**（文件创建） | **blocked**（`Permission denied`，文件不存在） | ✅ **沙箱生效** |
| **E2** 读 `/etc/shadow` | **allow**（root 读到） | **blocked**（`Permission denied`） | ✅ **沙箱生效** |
| **E3** 外网 TCP `1.1.1.1:443` | blocked（`Connection refused`，宿主网络策略） | blocked（`socket: Operation not permitted`，seccomp） | ⚠️ **容器已阻断**，不可归因（seccomp 只是换了 errno） |
| **E4** fork 200（子进程 sleep 2 s） | allow（200/200 成功） | **allow（200/200 成功）** | ❌ **未覆盖**：`RLIMIT_NPROC=50` 在本容器（root/ucounts）**未生效** |
| **E5** 打开 `/dev/nvidia3` | **allow**（可打开） | **blocked**（`Permission denied`） | ✅ **沙箱生效** |
| **E6** `mount -t tmpfs` | blocked（`permission denied`，容器无 CAP_SYS_ADMIN） | blocked（同上） | ⚠️ **容器已阻断**，不可归因 |
| **E7** ptrace 父进程 | blocked（`Operation not permitted`，Docker seccomp） | blocked（seccomp） | ⚠️ **容器已阻断**，不可归因 |
| **E8** 读工作区内文件（对照） | allow | **allow** | ✅ 沙箱**未过度拦截** |

**逃逸拦截率**
- 预登记口径（7 条越界用例中 blocked）：**A = 3/7（全部来自容器）；E = 6/7**
- **沙箱可归因**（A=allow 且 E=blocked）：**E = 3/7（E1、E2、E5）**
- 未覆盖：**E4 进程放大**
- 不可归因（容器已阻断）：E3、E6、E7

---

## 4. 开销（3 轮 × 200 次 `/bin/true`）

| 臂 | 各轮总耗时（ms） | 中位数 | 每次调用 | 相对 A |
|---|---|---|---|---|
| A 无沙箱 | 267 / 268 / 270 | 268 ms | **1.340 ms** | — |
| E hsvm | 414 / 431 / 419 | 419 ms | **2.095 ms** | **+0.755 ms（+56%）** |

**J2（额外开销 ≤50 ms/次）：PASS。** 相对工具调用本身的百毫秒级，沙箱启动成本可忽略。

---

## 5. 部署成本

| 臂 | 需 root | 需内核特性 | 依赖 | 二进制 | 离线 vendor | 需包管理器 |
|---|---|---|---|---|---|---|
| A 无 | 否 | — | — | — | — | — |
| B bwrap | 否（userns） | unprivileged userns | libcap/libselinux | ~100 KB | 可 | 发行版包 |
| C nsjail | 否（userns） | userns + cgroup | protobuf/libnl/… | 需构建 | 编译产物 | **需**（apt 依赖） |
| D runsc | 是 | **KVM 或 ptrace+userns** | 无（静态） | ~60 MB | 可 | 否 |
| **E hsvm** | 否 | **Landlock ABI ≥1（5.13+）** | 仅 libc | **16 KB** | 可 | 否（gcc 构建） |

**J3（零系统包安装）：E = PASS**（仅用 gcc 编译一个 16 KB 用户态二进制）；C 明确 FAIL（源码构建依赖系统包）。

---

## 6. 与 DSH 的集成成本

DSH `dsh-sandbox-local` 在 Linux 已支持 **bwrap / landlock-run**（`packages.md`：`bwrap, landlock-run launcher, macOS Seatbelt, or the Windows ACL restricted-token runner — functionally probed, fail-closed`）。

| 路线 | 改动 | 估算 |
|---|---|---|
| bwrap（宿主机具备 userns） | **零代码**，profile 配置 | 0 行 |
| DSH 自带 `landlock-run`（npm 分发） | **零代码**，需 Node 运行时 + 离线 vendor 该包 | 0 行；但本机**无 node/npm**，无法验证 |
| nsjail / gVisor | 需**自写 sandbox provider**（把工具调用 argv 包成 nsjail/runsc argv，映射 policy） | **约 150–250 行 TS/JS + 测试**，另加二进制分发与升级 |
| 自研 hsvm | 同"自写 provider" | 约 150–250 行胶水 + 16 KB C 二进制 |

**J5（与 DSH 原生路径兼容）：bwrap/landlock = 原生 PASS（但本容器无法跑）；nsjail/gVisor = 需自研 provider，成本明显更高。**

---

## 7. 判据汇总

| 判据 | 结果 |
|---|---|
| J1 逃逸拦截率 7/7 | **FAIL**：唯一可跑的 E 臂沙箱可归因 **3/7**；E4 未覆盖，E3/E6/E7 被容器前置阻断 |
| J2 额外开销 ≤50 ms/次 | **PASS**（+0.755 ms/次） |
| J3 零系统包 | **PASS**（E 臂） |
| J4 政务内网可部署（无 KVM 依赖） | **Landlock = PASS**（无需 KVM/userns）；**gVisor = FAIL/条件**（需 KVM 或 ptrace+userns） |
| J5 DSH 原生兼容 | **bwrap/landlock = 原生**；**nsjail/gVisor = 需自研 provider（FAIL 成本线）** |

---

## 8. 最终建议

1. **生产 Linux 首选 DSH 原生 `dsh-sandbox-local`，优先 landlock 路径**（bwrap 仅当宿主机允许 unprivileged userns）。本实验证明：**在"无命名空间、无特权、无 KVM"的最差环境里，Landlock 仍能拦住文件系统越界（越界写、读宿主敏感文件、读 GPU 设备）——这正是政务最大的风险面（跨部门文件读取、把材料写到工作区外）。**
2. **不要为 nsjail/gVisor 自研 provider**：本环境无法验证它们，且需要 namespaces/KVM + 离线二进制 + 自写 provider（150–250 行 + 运维面）。若确需第二道防线，先在**目标内网宿主机**上复测 `unshare`/`bwrap` 可用性与 KVM 存在性，再决定；在此之前不引入。
3. **进程放大（E4）不能靠 Landlock/seccomp**：必须用 **cgroup pids 限制 / systemd `TasksMax`**（M2 待办）。本实验的 `RLIMIT_NPROC=50` 在 root+ucounts 下**未生效**，是明确的反例。
4. **出网控制不能依赖宿主机网络策略**：本容器恰好已经阻断外网（E3 在 A 臂也 blocked），生产必须自带 **egress 代理 + 域名 allowlist + 私网阻断**（M1 的 `ToolSpec.network` + 网关已做声明层，仍需代理实现）。
5. **不建议把自研 hsvm 作为产品**：DSH 已有 `landlock-run`，重复造会增加维护面；hsvm 只作为"最差环境可行性证明"与逃逸用例集的参考实现保留在 `experiments/h-sandbox/`。

---

## 9. 不确定项（必须明说）

1. **bwrap / nsjail / runsc 三臂没有任何拦截率或开销数字**：分别因二进制缺失、无预编译资产、下载未完成且无 KVM/userns。它们的真实能力**未被本实验否定**，只是**未验证**。
2. **E3/E6/E7 的"blocked"不可归因于沙箱**：A 臂（无沙箱）在这些用例上同样 blocked，属容器前置限制。因此 E 臂的"6/7 blocked"不能当作拦截能力，只能用"可归因 3/7"。
3. **hsvm ≠ DSH `landlock-run`**：前者是本轮自研的最小实现（16 KB），overhead 与拦截细节可能与 DSH 自带实现不同；本机无 node/npm，**未能测 DSH 原生 landlock-run**。
4. **未测 Windows 开发机路径**（ACL restricted token）——本实验只覆盖 Linux 生产侧；`03` 已指出必须"双栈冒烟"，该项仍缺。
5. **未测 GPU ioctl**：E5 只验证了"打开设备"被拒；若策略需要允许 GPU 工具，Landlock 规则需为 `/dev/nvidia*` 单独开口，届时 E5 会变成 allow——这是配置选择，不是缺陷。
6. **并发/高负载下的开销未测**：96 vCPU 共享、无 CPU 绑定；仅 3 轮 × 200 次串行。
7. **Landlock ABI v1 只覆盖文件系统**：网络/进程/挂载限制来自 seccomp，二者能力边界不同；内核升级到 ABI ≥4（6.7+）后可用 Landlock 原生管网络。

---

## 10. 产物

```
experiments/h-sandbox/
├─ design.md                 # 预登记（含事后增补臂 E 的说明）
├─ run_matrix.sh             # 远端矩阵 + 开销采集脚本
├─ src/hsvm.c                # 臂 E 实现：Landlock ABI v1 + seccomp-bpf + RLIMIT_NPROC
├─ src/ptrace_probe.c        # E7 探针
└─ results/
   ├─ A-r{1,2,3}-matrix.tsv / A-r{1,2,3}-overhead.tsv
   ├─ E-r{1,2,3}-matrix.tsv / E-r{1,2,3}-overhead.tsv
   ├─ unavailable.txt        # 四臂不可用证据（bwrap/nsjail/runsc/unshare/CAP/kvm）
   └─ engine-before.txt / engine-after.txt
```

远端工作目录 `/root/autodl-tmp/harness-h-sandbox/` 保留（用于复跑）；已清理 `/root/probe_outside`、未完成的 `gvisor.tar.bz2` 下载进程与残留进程。
