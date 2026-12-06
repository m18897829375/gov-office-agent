# sandbox：生产权限形态与目标主机验证（T36）

> 本目录是 **T-05（沙箱与出网）的收口材料**：一份可合并的 profile 模板 + 一份必须在目标主机上跑完的清单。
> **本机无法验证的部分已明确标注**——不要把模板当成"已生效"。

## 1. 文件

| 文件 | 作用 | 验证状态 |
|---|---|---|
| `cordis.sandbox.patch.yml` | DSH profile 片段：read-only 沙箱、审批 ask、超时策略、检查点、L1/L2 插件、业务 MCP | ⚠️ **未在目标主机验证**（行 id/config 以目标安装版为准） |
| `target-host-checklist.md` | 8 组验证命令（命名空间/landlock/bwrap/KVM、沙箱生效、出网、cgroup pids、systemd、GPU、审计、供应链） | ✅ 命令本身可执行；结果取决于目标主机 |
| `README.md` | 本文件 | — |

## 2. 与 E142（对比实验 H）的对应

E142 在 AutoDL 容器实测：

- `unshare -Urm` → `EPERM`（seccomp 阻断命名空间）⇒ **bwrap 不可用**；
- 无 `/dev/kvm` ⇒ **gVisor(ptrace/KVM) 前置条件不满足**；
- `nsjail` 无预编译资产、源码构建需 apt ⇒ 按约束未装；
- **Landlock 可归因拦截 3/7**（越界写、`/etc/shadow`、GPU 设备），`fork 200` 未覆盖（root 下 `RLIMIT_NPROC` 不生效）；
- 开销：Landlock +56%（1.34 → 2.10 ms/次）。

因此本模板：

1. **默认走 landlock 路径**（`tool-sandbox-local.backend: auto`，首次启动必须看日志确认实际后端）；
2. **不写 bwrap 专用参数**（是否可用由 checklist §1.1 决定）；
3. **不引入 nsjail/gVisor 自研 provider**（E142 结论：不划算，除非目标主机支持且有明确需求）；
4. **进程限制交给 cgroup pids / systemd `TasksMax`**（checklist §4）；
5. **出网交给 egress 代理 + 域名 allowlist + 私网阻断**（checklist §3），L1 的 `network` 声明是第二道闸。

## 3. L1 出网声明的两层含义（T36 新增）

`policy/tools.yaml` 的每个工具必须声明 `network`：

- `none`：不允许任何出网；参数里出现 URL / IPv4 / `host:port` ⇒ `deny(EGRESS_ATTEMPT)`；
- `allowlist`：只允许 `policy.yaml` 的 `egress.allowlist` 域名；越界 ⇒ `deny(EGRESS_NOT_ALLOWED)`；
- 缺失 ⇒ `deny(EGRESS_UNDECLARED)`（fail-closed）。

注意这是**参数级启发式**，不是网络隔离：真正的隔离必须在网络层（§3.1）。它能挡住"模型把 URL 塞进工具参数"这一类，
挡不住"工具自己偷偷出网"。两者必须同时存在。

### 3.1 网络隔离三层（T39 新增）

| 层 | 组件 | 拦什么 | 拦不住什么 |
|---|---|---|---|
| ① 参数级 | L1 `egressCheck`（`plugins/gov-pre-execute`） | 模型把 URL / IPv4 / `host:port` 塞进工具参数 | 工具内部硬编码出网 |
| ② 网络代理 | `sandbox/egress_proxy.py` | 出站 TCP 的域名 / 端口 / 私网目标 / 云元数据地址 | UDP/ICMP；TLS 内容（不终结） |
| ③ 目标主机 | 防火墙 / 安全组 / 容器网络策略 | 绕过代理的直连、UDP、DNS 外泄 | ——（最后一道，必须配） |

**代理用法**（目标主机）：

```bash
# 1) 起代理（只监听回环；生产用 systemd 托管）
#    生产**必须** GOV_ENV=prod：它会禁止 --allow-private-for-test（启动期 exit 2）
export GOV_ENV=prod
python harness-v1/sandbox/egress_proxy.py \
  --bind 127.0.0.1 --port 8888 \
  --allowlist harness-v1/sandbox/egress_allowlist.example.yaml \
  --audit /var/log/gov/egress.ndjson
# 本机测试才允许放行回环/私网：必须**双开关**同时给出，且 GOV_ENV 非 prod
#   --allow-private-for-test --allow-list-allow-private

# 2) 把代理注入工具进程（只注入服务账号，不要全局）
export HTTP_PROXY=http://127.0.0.1:8888
export HTTPS_PROXY=http://127.0.0.1:8888
export NO_PROXY=127.0.0.1,localhost
```

启动时会打印 `mode=prod|dev allow_private_for_test=True|False listen=... max_conns=...`，
审计与日志必须核对这一行：**生产出现 `mode=dev` 或 `allow_private_for_test=True` 即为配置错误**。

判定顺序是固定的：**先 allowlist（DNS 之前）→ 端口白名单 → 解析 → 逐 IP 校验**；
云元数据地址（`169.254.169.254` / `169.254.170.2` / `100.100.100.200` / `fd00:ec2::254`）**永远拒绝**，
即使被误写进 allowlist、即使开了 `--allow-private-for-test`。

审计：每连接一行 NDJSON（`ts/client/method/host/port/decision/reason/resolved_ips`），
可直接与 `eval/gate.py` 的 SLO、`obs/cost.py` 的归因并列分析。

## 4. 使用顺序（目标主机）

1. 按 `target-host-checklist.md` 从 §1 跑到 §8，**全部通过**再继续；
2. 把 `cordis.sandbox.patch.yml` 合并进目标 profile，**逐行核对 id/schema**（`dsh` inspect 或 `packages.md`）；
   启动参数必须是 **`--permission-mode read-only --approval-policy ask`** ——
   `never` 会在 dispatch 前直接拒绝、answerer 根本不被调用（E136），`danger-full-access` 禁止出现在生产；
3. 用 `supply/startup_guard.py` 跑一次供应链闸门（应 PASS）；
4. `deploy/serve_api.py` 启动时会在绑定端口前**再跑一次**闸门（T30 已接线）；
5. 用 A3 22 步链做一次端到端回归（`read-only` + `ask`，不得出现 `danger-full-access`）；
6. 出网与资源限制按 §3/§4 做**负向测试**（越界必须失败）。

## 5. 已知未验证（不要对外宣称）

- Linux 上 `tool-sandbox-local` 的实际后端（bwrap vs landlock）；
- 各 DSH 行的 row id 与 config schema（以目标安装版 `packages.md` 为准）；
- systemd 单元未在真实 systemd 环境实跑（`deploy/systemd/`）；
- 多 worker 部署下熔断/预算状态是进程内的（需共享存储，见 `api/routing.py` 注释）；
- **egress 代理未在目标主机实测**（本机只用 `127.0.0.1` stub 验证判定与隧道；真实 DNS、TLS、代理链路需按 checklist §3.4/§3.5 验）；
- **生产必须 `GOV_ENV=prod`**：否则 `--allow-private-for-test` 不会被环境断言拦住（该开关还需 `--allow-list-allow-private` 双开关，单开关直接 exit 2）；
- egress 代理**只覆盖 TCP**：UDP/ICMP、DNS 外泄、以及"进程绕过 `HTTP(S)_PROXY` 直连"必须由目标主机防火墙兜底；
- GPU 设备是否应映射进沙箱（取决于工具链是否需要 GPU，默认不映射）。
