# DSH 离线 payload（运行期依赖，**不在 bundle 内**）

> WP13-B2b2。本目录只放**怎么把 DSH 本体弄上目标机**的说明与安装脚本。
> `bundle/` 里**没有** DSH 本体，也没有模型权重 / CUDA / vLLM。

## 1. 为什么不在 bundle 里

| 项 | 体积 | 结论 |
|---|---|---|
| `deploy/bundle/`（Python 侧 + wheels + 夹具） | 约 29 MB（tgz） | 随包发布，可校验、可回滚 |
| DSH 本体（`DeepSeek Harness` 安装目录） | 约 **1.08 GB** | **独立离线 payload**，按机器平台单独分发 |
| 模型权重 | 约 18 GB | 模型交付线单独落盘（不在本包） |

把 1.08 GB 塞进 29 MB 的离线包只会让包不可搬运，也让"包完整性 sha256 清单"失去意义。
所以口径是：

- **`dsh/`（Python 接线：`run_task.py` / `setup_home.py` / profile 模板）已入包**；
- **`mcp/business_server.py`（业务 MCP server）已入包**；
- **DSH 本体是运行期依赖**，由 `install_dsh.ps1` / `install_dsh.sh` 从离线 payload 安装并**校验版本**；
- 装完必须能回答"这台机器上的 DSH 是 rc.5"，否则 `verify_install.py` 的 `dsh_runtime` 直接 **FAIL**（不 SKIP）。

## 2. 版本口径（不可自选）

- 冻结 **`0.2.2-rc.5`**（ADR 0001）。升级必须过评测门禁 + 回滚演练，不属于日常变更。
- 校验方式（两平台同一条命令形态，与 `dsh/run_task.py` 的启动形态一致）：

```text
<GOV_DSH_EXE> --expose-internals <GOV_DSH_CLI> --version   # 期望精确输出 0.2.2-rc.5
```

- Windows 桌面版需要 `ELECTRON_RUN_AS_NODE=1`（让 electron 以 node 跑 `cli.js`）；安装脚本会自己设。

## 3. 准备 payload（三选一）

| 形式 | 怎么来 | 说明 |
|---|---|---|
| **目录（推荐）** | 从有网的同架构机器装好 rc.5，把整个安装目录拷出来 | 可复算、无安装器参数，`--payload <目录>` 直接复制 |
| zip / tar.gz | 把上面的目录打包 | Windows 用 `Expand-Archive`，Linux 用 `tar`/`unzip` |
| 官方安装包（.exe） | 官方离线安装器 | 脚本尝试 NSIS 静默安装 `/S /D=<target>`；装完**仍按 `--version` 校验** |

Windows（打包示例）：

```powershell
Compress-Archive -Path "$env:LOCALAPPDATA\Programs\DeepSeek Harness\*" `
                 -DestinationPath D:\offline\dsh-0.2.2-rc.5-win-x64.zip
```

Linux（打包示例；在已装 rc.5 的机器上）：

```bash
tar -C /opt/deepseek-harness -czf dsh-0.2.2-rc.5-linux-x64.tar.gz .
```

## 4. 安装

Windows：

```powershell
# 解包到 C:\gov\deepseek-harness 并校验 rc.5
.\install_dsh.ps1 -Payload D:\offline\dsh-0.2.2-rc.5-win-x64.zip -Target C:\gov\deepseek-harness

# 已装好，只想校验
.\install_dsh.ps1 -VerifyOnly -Target C:\gov\deepseek-harness
```

Linux：

```bash
sudo ./install_dsh.sh --payload /root/offline/dsh-0.2.2-rc.5-linux-x64.tar.gz \
                      --target /opt/deepseek-harness

# 已装好，只想校验
sudo ./install_dsh.sh --verify-only --target /opt/deepseek-harness
```

两个脚本都会打印 `GOV_DSH_EXE` / `GOV_DSH_CLI` 的**实际值**；给了 `--env-file` / `-EnvFile`
就顺手写进 `gov.env`（Linux 建议 `/etc/gov/gov.env`，权限 0640）。

**没有 payload 时**：脚本打印可操作的获取步骤并以退出码 **2** 结束——**不会**伪造"装好了"。

## 5. 接入业务链路

装完把下面三项写进 `/etc/gov/gov.env`（`gov-api.service` / `gov-web.service` 都读它）：

```bash
GOV_DSH_EXE=/opt/deepseek-harness/deepseek-harness
GOV_DSH_CLI=/opt/deepseek-harness/resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js
# profile **名**（不是路径）；供应链闸门的 GOV_DSH_PROFILE 是 patch 文件路径，语义不同
GOV_DSH_PROFILE_NAME=biz
```

`GOV_DSH_HOME` / `GOV_DSH_REPO` / `GOV_DSH_PYTHON` / `GOV_DSH_SESSION_ROOT` 由
`systemd/gov-web.service` 的 `Environment=` 给出（见该文件注释）；`install.sh` 已把
`dsh-home` 部署到 `<target>/app/harness-v1/dsh/dsh-home`。

> ⚠ 裸 `DSH_HOME` / `DSH_PROFILE` 是**宿主 DSH 运行时自己**的变量（桌面版是 `~/.dsh`
> 与 `desktop`）。业务进程里不要覆盖它们，否则会把宿主 home 当业务 home。

## 6. 已知边界（如实写）

- **`install_dsh.sh` 未在真实 Linux DSH 发行包上验证过**：本机只有 Windows 桌面版 rc.5，
  Linux 侧按"electron 主程序 + `resources/app.asar/.../cli.js`"的布局写。payload 布局不同时
  脚本会**明确失败并回显原始输出**，请手工确认调用形态后设 `GOV_DSH_EXE` / `GOV_DSH_CLI`
  （`verify_install.py` 的 `dsh_runtime` 会按同一口径判定）。
- **`cli.js` 在 `app.asar` 归档里**：`Path.is_file()` 看不到归档内部，所以脚本**不按存在性**
  校验 cli.js，只按"探针能否输出正确版本"判定。
- 桌面版 `.exe` 是 **GUI 子系统**：PowerShell 的 `&` 不会等待也拿不到输出，脚本用
  `Start-Process -Wait` + 重定向文件取 `rc` / `stdout`。
- NSIS 静默安装参数（`/S`、`/D=`）是 Electron 安装器的常见形态，**未在本 payload 上实测**；
  失败就退回"目录复制"这一条路。
- 本 payload **不含**模型权重 / vLLM / CUDA / 6017 引擎；6017 未就绪时业务 Web 服务会拒绝启动
  （见 `deploy/README.md` §5）。
