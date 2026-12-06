# WP4 Runbook：服务化 + 崩溃自拉起（目标机实跑版）

> 目标机：`ssh -p 19130 root@connect.westd.seetacloud.com`
> （`autodl-container-d56wh1f4uf-e57835c5`，Ubuntu 20.04.5 / kernel 5.15 / 96 核）
> 本轮实跑路径：包 `/root/gov-deploy`、安装 `/root/gov`、配置 `/etc/gov`、状态 `/root/gov/state`、端口 `18080`。
> 生产标准路径：`/opt/gov`、`/etc/gov/gov.env`、`/var/lib/gov`、端口 `8080`。

## 0. 目标机的三条硬事实（决定了本轮怎么交付）

| 事实 | 实测 |
|---|---|
| **PID 1 = bash，没有 systemd daemon** | `ps -p 1 -o comm=` → `bash`；`systemctl is-system-running` → `offline` |
| **无 Docker** | `docker`/`dockerd` 都 MISSING，无 `/var/run/docker.sock` |
| **容器无 CAP_SYS_ADMIN 且 seccomp 生效** | `CapEff=00000000a80425fb`、`Seccomp: 2` → `unshare -n` 返回 `EPERM` |

推论：
1. systemd 单元**只能交付、不能在本机点亮**——本文所有"已验证"字样都不含 systemd；
2. 自拉起必须另找载体 → 本轮用 **watchdog 脚本实跑并留证据**；
3. "断网"不能靠网络命名空间 → 改用 **LD_PRELOAD 拦截 `connect()`/`getaddrinfo()`**（见 `dependency-audit.md` §1 与 `evidence/03-nonet-selftest.log`）。

## 1. 交付物清单

| 文件 | 用途 | 本机验证状态 |
|---|---|---|
| `systemd/gov-api.service` | 控制面 API（生产形态，`/opt/gov`） | ❌ **未在真机验证**（无 systemd） |
| `systemd/gov-tunnel.service` | 运维反连隧道（`-R 18080:127.0.0.1:8080`） | ❌ **未在真机验证**；需现场填网关地址 |
| `systemd/pacer.service` | Pacer 调度代理（6020→6017，E126 参数） | ❌ **未在真机验证**；Pacer 代码不在本包 |
| `watchdog/gov-watchdog.sh` | 进程看护（等价于 `Restart=always` + `RestartSec=3`） | ✅ **已实跑**，8 次重启 |
| `watchdog/kill_test.sh` | `kill -9` → 恢复耗时测量 | ✅ **已实跑**，3 轮 |

## 2. 生产（有 systemd 的机器）怎么用

```bash
sudo install -m 644 _wp4_e195/systemd/gov-api.service    /etc/systemd/system/
sudo install -m 644 _wp4_e195/systemd/gov-tunnel.service /etc/systemd/system/
sudo install -m 644 _wp4_e195/systemd/pacer.service      /etc/systemd/system/
sudo systemd-analyze verify /etc/systemd/system/gov-api.service   # 语法+依赖自检
sudo systemctl daemon-reload
sudo systemctl enable --now gov-api
sudo systemctl status gov-api --no-pager
curl -fsS http://127.0.0.1:8080/v1/healthz; echo        # 期望 200 + {"status":"ok",...}
journalctl -u gov-api -n 200 --no-pager
```

关键单元参数（`gov-api.service`）：
- `Restart=always`、`RestartSec=3`、`StartLimitBurst=5/60s`（防抖：起不来的服务不会无限拉）；
- `IPAddressAllow=localhost` + `IPAddressDeny=any`：**出站只允许回环**，把"零外部依赖"变成内核强制；
- `ProtectSystem=strict` + `ReadWritePaths=/var/lib/gov /var/log/gov`：只写状态目录；
- `GOV_DSH_PROFILE` / `GOV_SUPPLY_ALLOWLIST` 走 `EnvironmentFile`，**不进命令行**（避免 `ps` 泄漏）。

## 3. 本机（无 systemd）实跑：watchdog

### 3.1 启动

```bash
# 前置：已 install.sh 装好 /root/gov；已建 nonet.so；已生成 /etc/gov 的 profile+allowlist
cd /root/gov-deploy/wp4/watchdog
nohup setsid bash gov-watchdog.sh > /root/gov/state/watchdog.out 2>&1 &

# 确认（不要用 pkill，见 §3.4）
pgrep -xf 'bash gov-watchdog.sh'
cat /root/gov/state/api.pid
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:18080/v1/healthz
```

### 3.2 它做什么

| 行为 | 实现 |
|---|---|
| 探活 | 每 3 s `curl -m 2 http://127.0.0.1:18080/v1/healthz`，非 200 即判定异常 |
| 重启 | 读 `/root/gov/state/api.pid` → 只 `kill -TERM/-9` **这一个 pid** → 重新 `nohup serve_api.py` |
| 记录 | `/root/gov/state/watchdog.log`（`WATCHDOG start` / `HEALTH FAIL` / `START` / `RECOVERED`，ISO 时间） |
| 运行环境 | 与手工启动一致：`LD_PRELOAD=nonet.so`、`GOV_API_KEYS`、`GOV_DSH_PROFILE`、`GOV_SUPPLY_ALLOWLIST` |

### 3.3 实跑证据（kill -9 → 自拉起）

| 轮次 | 杀掉的 pid | 新 pid | **恢复耗时** |
|---|---|---|---|
| 1 | 17204 | 17446 | **2704 ms** |
| 2 | 17446 | 17512 | **932 ms** |
| 3 | 17512 | 17588 | **940 ms** |

**最坏 2.70 s ≪ 30 s 验收线**（三轮实测 2704 / 932 / 940 ms）。
全程 `watchdog.log` 共 8 次 `HEALTH FAIL → START → RECOVERED`，无一次未恢复。
证据文件：`evidence/10-watchdog-kill-x3.log`；`evidence/09-watchdog-kill-test.log` 是它的
**逐字节副本**（两份 sha256 相同 `c88690fe…440e7`），仅为文件名引用保留，**不代表第二次独立实验**。

### 3.4 停止（纪律）

```bash
# 只停我们自己 pid 文件里的进程
kill "$(cat /root/gov/state/api.pid)" 2>/dev/null
kill "$(pgrep -xf 'bash gov-watchdog.sh')" 2>/dev/null
# 严禁 pkill -f serve_api / pkill -f python：同机上还有 vLLM 引擎与其它子代理的任务
```

### 3.5 与 systemd 的差异（必须知道的 6 条）

| 维度 | systemd | 本 watchdog |
|---|---|---|
| 重启判定 | 进程退出（`Restart=always`） | **健康探测失败**（进程活着但 hang 也会拉） |
| 开机自启 | `enable` + `WantedBy=multi-user.target` | ❌ 无；机器/容器重启后需手工再起 |
| 依赖排序 | `After=/Wants=` 显式 | ❌ 无；靠脚本顺序 |
| 资源隔离 | cgroup + `ProtectSystem` 等 | ⚠ 仅 LD_PRELOAD 断网，无 cgroup |
| 日志 | journald（`journalctl -u`） | 文本文件（`watchdog.log` + `api.log`） |
| 停服语义 | `systemctl stop` 一把停 | 必须按 pid 文件停，**禁止按名字杀** |

结论：watchdog 是"**能自拉起、但不能代替 systemd 的隔离与开机自启**"的生产过渡件。
上 systemd 机器后应直接切单元文件，watchdog 同时停掉（否则两个会抢 18080/8080）。

## 4. 常见故障

| 症状 | 原因 | 处置 |
|---|---|---|
| `REFUSING TO START: GOV_API_KEYS is empty` | 环境没带 key | 配 `GOV_API_KEYS`，fail-closed 是设计 |
| `supply gate BLOCKED` + `SCRIPT_MISSING`/`SCRIPT_HASH_DRIFT` | allowlist 里的 `server_file` 路径不对或脚本变了 | 重跑 `03_setup_gate.sh` 重算 sha256；**不要**手改 allowlist |
| watchdog 反复 `HEALTH FAIL` | 端口被占 / policy 编译失败 / venv 损坏 | 看 `/root/gov/state/api.log`；先手工跑一次 `serve_api.py` 看真实报错 |
| 恢复耗时 > 10 s | 机器负载高，或 `uvicorn` 启动慢 | 调 `GOV_WATCH_INTERVAL=2`；或上 systemd 用 `RestartSec=1` |
| `unshare -n` 报 `Operation not permitted` | 容器无 CAP_SYS_ADMIN | 预期行为；用 `nonet.so` 断网口径 |
| `curl /health` 404 | 本项目路由是 **`/v1/healthz`** | 用 `/v1/healthz` |

## 5. 生产切换 checklist

1. 目标机装 systemd（真实机/云主机，不是本容器）；
2. 按 `runbook.md` §1 用 `/opt/gov` 重装一遍并 `--verify`；
3. 部署三单元 → `systemd-analyze verify` → `enable --now gov-api`；
4. 停 watchdog（按 pid 停），确认只剩一个 `serve_api` 进程；
5. 复跑 `kill -9` 演练：`systemctl show gov-api -p NRestarts` 应 +1，`/v1/healthz` 自动回 200；
6. 记录：`systemctl cat gov-api` + `NRestarts` + 恢复耗时，补进本 runbook。
