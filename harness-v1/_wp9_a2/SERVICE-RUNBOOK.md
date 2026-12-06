# 服务化 Runbook：SSH 隧道 + Pacer（Windows 侧看护）

件：`_wp9_a2\service.ps1`（看护 + 自拉起）· 实测记录：`_wp9_a2\evidence-service-recovery-6018.log`
状态目录：`_wp9_a2\state\<TunnelPort>-<PacerPort>\`（6017/6020 与 6018/6021 两套实例互不干扰）

## 1. 与 `_wp4_e195` systemd 单元的对应关系

| systemd（`_wp4_e195/systemd/`） | 本脚本 | 语义对照 |
|---|---|---|
| `gov-tunnel.service` `ExecStart=/usr/bin/ssh -N -o ExitOnForwardFailure=yes … -R …` | `Start-Tunnel`（`ssh -N -L 6017:127.0.0.1:6017`） | 方向不同：e195 是**反连** `-R` 给运维网关；本机是**正向** `-L` 把远端 vLLM 拉到本地 6017 |
| `gov-tunnel.service` `Restart=always` / `RestartSec=5` | 看护循环每 `IntervalSec` 探"pid 活 + 本地端口 Listen"，死即重拉 | 端口 Listen 比 pid 更硬（半死连接会被判死） |
| `pacer.service` `ExecStart=/opt/pacer/venv/bin/python -m pacer` | `Start-Pacer`（`<Python311> -m pacer`，`WorkingDirectory=<PacerDir>`） | 同一份 `PACER_*`（E126 生产口径：`MAX_IN_FLIGHT=16`/`PACE_MS=100`/`KV 0.80/0.70`/`AGING=60`） |
| `pacer.service` `Restart=always` / `RestartSec=3` | 探 `GET /healthz` 是否 200，否则重启 | 进程活着但卡死也能被抓到 |
| `pacer.service` `After=network-online.target gov-api.service` | **固定启动顺序**：隧道就绪（端口 Listen）→ 才起 Pacer | Pacer 的 `PACER_ENGINE_BASE` 指向隧道口，隧道没起时启 Pacer 只会拿到连接拒绝 |
| `_wp4_e195/watchdog/gov-watchdog.sh` | `-Action run` 看护循环 | 同一纪律：**只杀 pid 文件里的进程**，绝不 `pkill`/按名字杀（同机还有别人的实验） |
| `StartLimitIntervalSec/Burst` | 未实现（每轮固定重试） | 差异已知：Windows 侧不做速率限制，靠 `supervisor.log` 观测 |

## 2. 一次性/日常命令

```powershell
cd C:\Users\ASUS\Desktop\agent开发项目\harness-v1

# 状态（JSON：pid/存活/端口 Listen/healthz 200）
powershell -NoProfile -File _wp9_a2\service.ps1 -Action status

# 启动（拉起 supervisor，supervisor 里按"先隧道后 Pacer"顺序起两个子进程）
powershell -NoProfile -File _wp9_a2\service.ps1 -Action start

# 停止（只停本实例的 pacer → tunnel → supervisor，按 pid）
powershell -NoProfile -File _wp9_a2\service.ps1 -Action stop

# 前台看护（调试用；Ctrl+C 结束）
powershell -NoProfile -File _wp9_a2\service.ps1 -Action run
```

参数（默认值即生产）：`-TunnelPort 6017 -PacerPort 6020 -RemotePort 6017 -SshPort 19130
-SshHost connect.westd.seetacloud.com -KeyName autodl_3090 -IntervalSec 5`。

> ⚠ `-Action start` 用 `Win32_Process.Create` 拉起 supervisor，目的是**脱离调用者的进程树**：
> 从交互 PowerShell 里 `Start-Process` 的话，那个窗口一关（或作业对象一清理）会把
> supervisor + tunnel + pacer 整条链带走，看护等于没有。同理，**观察它请用 `-Action status`
> 或读 `state\<实例>\supervisor.log`**，不要指望它把日志打到你的终端（它没有控制台）。

## 3. 实测记录（6018 / 6021，**没有动生产 6017**）

主记录：`_wp9_a2\evidence-service-recovery-6018.log`（21:48 第一轮，含 starter→自愈全序列）；
收尾复核：`_wp9_a2\evidence-service-recovery-6018.log` + `evidence-service-status-6018.json`
（21:51 第二轮，用最终版脚本 + 回落启动方式）。

**第一轮（21:48，Start-Process 启动方式）**

| 时刻 | 事件 | 说明 |
|---|---|---|
| 21:48:05 | `START tunnel pid=42344 local=6018` | 第一个起的 |
| 21:48:06 | `START pacer pid=24012 port=6021 engine=http://127.0.0.1:6018` | 隧道端口 Listen 之后才起 |
| 21:48:08 | `PACER healthz_ok=True` | 到可用 **6 s** |
| 21:48:18 | `TUNNEL down (pid=42344) -> restart` | 手工 `Stop-Process` 杀隧道 |
| 21:48:22 | `TUNNEL recovered pid=42300` | 恢复 **4 s**（含 ssh 建连） |
| 21:48:35 | `PACER down/unhealthy (pid=24012) -> restart` | 手工杀 Pacer |
| 21:48:37 | `PACER recovered pid=40724 healthz_ok=True` | 恢复 **2 s** |

**第二轮（21:51–21:53，最终版脚本；`mode=Start-Process` 回落）**

| 时刻 | 事件 |
|---|---|
| 21:51:44 | `START tunnel pid=39816` → 21:51:45 `START pacer pid=42900` → 21:51:47 `healthz_ok=True` |
| 21:53:53 | `TUNNEL down (pid=39816) -> restart` |
| 21:53:57 | `TUNNEL recovered pid=28504`（**4 s**） |
| 21:54:06–07 | `STOP pacer` → `STOP tunnel`（按 pid，干净退出） |

结论：**杀隧道 → 4 s 自愈（两轮一致）；杀 Pacer → 2 s 自愈；启动顺序严格"先隧道后 Pacer"。**
测试实例已 `-Action stop` 清理；收尾复核只剩生产进程 `6017 → ssh pid 36392`、
`6020 → python(pacer) pid 39332`，`ssh.exe` 全局仅 1 个。

### 3.1 启动方式（实测差异，必须知道）

`-Action start` 先试 `Win32_Process.Create`（脱离调用者进程树），**本机失败**：子进程秒退
（日志里 `Access is denied.`，怀疑中文路径 + session 0 代码页）。脚本会自动回落到
`Start-Process`，并把 `mode=` 打出来：

```
supervisor pid=41788 state=…\state\6018-6021 mode=Start-Process (与启动它的窗口同生死)
```

所以：**想让它在关掉窗口后继续跑，必须从一个不会被关掉的会话启动**
（例如 `schtasks`/服务里起，或开一个专用 PowerShell 窗口放着）。
WMI 那条路在别的机器上可能可用（脚本会自己试并打印 `mode=detached (WMI)`）。


## 4. 切到生产 6017/6020 的操作步骤（**未执行，等 lead 放行**）

现在的 6017/6020 是**手工进程**（`ssh` pid 36392、`python -m pacer` pid 39332）。
切换会瞬间断开 `127.0.0.1:6017`，正在跑的 e2e / 别人的实验会 502，所以：

1. **挑空窗**：确认没有在跑的 `run_e2e.py --engine dsh`、没有 Pacer soak（`state/*/status.json`
   + `http.ndjson` 读写时间）。
2. **记现状**（出事可回滚）：
   ```powershell
   Get-CimInstance Win32_Process -Filter "ProcessId=36392 or ProcessId=39332" |
       Select-Object ProcessId, CommandLine | Format-List
   # 期望：ssh -N -L 6017:127.0.0.1:6017 root@connect.westd.seetacloud.com   /   python -m pacer
   ```
3. **先停手工进程（只按 pid，不按名字）**：
   ```powershell
   Stop-Process -Id 39332 -Force     # pacer 先停，避免它继续往将断的隧道转发
   Stop-Process -Id 36392 -Force
   ```
4. **交给看护起**（同一套参数）：
   ```powershell
   powershell -NoProfile -File _wp9_a2\service.ps1 -Action start
   powershell -NoProfile -File _wp9_a2\service.ps1 -Action status
   ```
   期望：`tunnel_listening=true`、`pacer_healthz_200=true`、`supervisor_alive=true`。
5. **验收**：`curl http://127.0.0.1:6020/healthz` → 200；
   `curl http://127.0.0.1:6017/v1/models` 能列出 `moe-a3b`；再跑一次小 e2e 确认 6017 通。
6. **回滚**：`-Action stop`，然后按第 2 步记下的两条命令行手工 `Start-Process` 起回原样。

> 纪律（沿用 `pacer.service` 注释）：**Pacer 耐久跑期间不要 restart**——会打断 soak 的时序证据。
> 真的要重启，先在报告里注明时间窗。

## 5. 已知边界

- **没有开机自启**：`-Action start` 是本会话内的"服务化"，机器重启后要再跑一次。
  需要真自启时用任务计划（`schtasks /create /sc onlogon /tn gov-tunnel-pacer /tr "…"`），
  本次未做——它改的是系统状态，超出本卡范围。
- **崩溃计数/退避**：目前固定 `IntervalSec` 重试，没有 systemd 的 `StartLimitBurst` 熔断；
  `supervisor.log` 里能看到重启序列，读数自行判断。
- **Pacer 代码位置**是仓库外的 `C:\Users\ASUS\Desktop\workspace\pacer`（与 e195 的 `/opt/pacer` 对应），
  `python -m pacer` 必须在该目录下跑（`-WorkingDirectory` 已写死，可用 `-PacerDir` 覆盖）。
