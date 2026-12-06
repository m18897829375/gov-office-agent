# WP13-B2b2 证据（Windows 装后自检 + bundle 构建）

> 执行：SA-2B2 子代理（DeepSeek-Flash），2026-12-01 19:2x–19:5x（Asia/Shanghai）
> 工作目录：`C:\Users\ASUS\Desktop\agent开发项目\harness-v1`
> 原则：只改 `deploy/**`、`scripts/web_server.py` 的一处变量名、相关测试与文档；
> **不启停**任何引擎/隧道/进程，不碰真实数据。

## 1. 本目录文件

| 文件 | 内容 |
|---|---|
| `build.log` | `build_bundle.py --profiles windows,linux --reuse-wheels` 控制台全文 |
| `checksums-check.log` | 三套 `checksums*.txt` 逐条 sha256 复核（468 / 467 / 467 条） |
| `checksums-entries.txt` | 关键条目举证：`dsh/`、`mcp/`、`review/`、`scenarios/`、`web/`、`mcp-1.27.0` wheel |
| `install.log` | `install.ps1 -Verify -SkipPytest` 控制台全文（离线安装 → 部署 dsh-home → 自检） |
| `install-info.json` | 装后 `install-info.json`（含 `dsh_repo` / `dsh_home` / `dsh_profile`） |
| `dsh-setup.json` | `dsh/setup_home.py --json` 摘要（8 项动作、模板与 home 副本同 sha256） |
| `verify-report.json` | `verify_install.py` 报告（11 项，`--skip-pytest`） |

## 2. 构建

```powershell
python deploy\bundle\build_bundle.py --profiles windows,linux --reuse-wheels
```

结果（见 `build.log`）：

| 项 | 值 |
|---|---|
| tree | **428 文件** = `harness-v1` 398 + `agent-eval-v1` 30；`tree_consistent=true` |
| runtime dirs 自检 | OK（17 个目录，含 `dsh` / `mcp` / `review` / `scenarios` / `web`） |
| wheels | windows **40**（19.8 MB）/ linux-cp311 **39**（16.1 MB）/ linux-cp312 **39**（16.1 MB） |
| checksums | windows **468** 条 / cp311 **467** / cp312 **467** |
| `full_download` | `false`（复用已有 wheels + 定向 `pip download` 补 mcp 依赖） |

**mcp wheel 来源**：构建期 `python -m pip download --only-binary=:all: -r deploy/requirements-bundle.in`
（`mcp==1.27.0` 与其传递依赖），落进三套 `wheels*` 目录。
`mcp-1.27.0-py3-none-any.whl` 的 sha256 = `5ce1fa81614958e267b21fb2aa34e0aea8e2c6ede60d52aba45fd47246b4d741`。

Linux profile 的 wheel 解析有个坑（已写进 `build_bundle.py` 注释）：
pip 的 `--platform` **不按目标平台重算环境标记**，`mcp` 的 `pywin32; sys_platform == "win32"`
会去找 pywin32 的 manylinux wheel 并失败。现在改为"先在构建机解析闭包 → 再按目标平台
`--no-deps` 下同一组版本"，并在 `WINDOWS_ONLY_DISTS` 里剔掉 pywin32。

## 3. 校验和自检

```powershell
python deploy\check_checksums.py deploy\bundle      # 等价 sha256sum -c，跨平台
```

```
checksums.txt:            468 ok / 0 bad / 0 missing
checksums-linux-cp311.txt: 467 ok / 0 bad / 0 missing
checksums-linux-cp312.txt: 467 ok / 0 bad / 0 missing
TOTAL: PASS
```

## 4. 装后自检（Windows，DSH 本机已装 rc.5）

```powershell
$env:GOV_DSH_EXE = "$env:LOCALAPPDATA\Programs\DeepSeek Harness\DeepSeek Harness.exe"
$env:GOV_DSH_CLI = "$env:LOCALAPPDATA\Programs\DeepSeek Harness\resources\app.asar\dsh\node_modules\@deepseek-ai\dsh-desktop-host\lib\cli.js"
.\deploy\install.ps1 -Target $env:TEMP\gov-install-b2b2 -Verify -SkipPytest
```

结果：**11/11 PASS（9.1 s）**，退出码 **0**（`--skip-pytest` 口径，pytest 项不跑）。
其中：

| 检查 | 结果 | 关键 detail |
|---|---|---|
| `imports` | PASS | 修掉 `ModuleNotFoundError: review` 后通过（`review`/`scenarios`/`web` 已入包） |
| `dsh_files` | PASS | `dsh/` 6 个关键文件 + `mcp/business_server.py` 均在 |
| `dsh_home` | PASS | `setup_home --check` → `ok=true`，模板与 home 副本 sha256 相同 |
| `dsh_profile` | PASS | `dsh-home/profiles/biz` 下 `cordis.patch.yml` / `package.json` / `@gov/*` 齐 |
| `mcp_server` | PASS | `py_compile` 通过；`import mcp` = **1.27.0** |
| `dsh_runtime` | PASS | `--version` 精确 **`0.2.2-rc.5`** |

装后 `install-info.json` 记录 `dsh_repo` / `dsh_home`（`<target>/app/harness-v1/dsh/dsh-home`）/
`dsh_profile=biz` / `dsh_setup_home=true`；`dsh-setup.json` 的 8 项动作含 "created …/sessions"。

## 5. 未验证项（不要当成"通过"）

| 项 | 状态 | 原因 |
|---|---|---|
| Linux 装后自检（`install.sh --verify`） | **未验证** | 本机无 Linux、无 systemd；`install.sh` / `install_dsh.sh` 只做静态审查 |
| `install_dsh.sh` 在真实 Linux DSH payload 上 | **未验证** | 本机只有 Windows 桌面版 rc.5；脚本会在布局不同时明确 FAIL |
| systemd 单元实跑（`gov-web.service`） | **未验证** | 无 systemd 环境，只做字段审查 |
| 装后全量 pytest（含 965 用例） | **未跑**（本次用 `-SkipPytest`） | 装后 pytest 需要完整 tests + 夹具；开发仓已跑 965 passed |
| `AGENT_EVAL_ROOT` 覆盖路径 | **未验证** | 只用默认同级 `agent-eval-v1/` 构建过 |

## 6. 顺带修复的两个既有缺陷

1. **包缺 `review` / `scenarios` / `web`**：`api/scenarios.py`、`mcp/business_server.py`、
   `scripts/web_server.py` 直接 import 或按路径读它们，装后 `import api.app` 会
   `ModuleNotFoundError: review`。本次入包，并把这三个入口文件纳入静态导入扫描。
2. **同级 `agent-eval-v1/` 缺失时构建会静默丢夹具**：重跑构建会把 tree 里的 110 题题集与
   两套固定预测集删掉，装后 `pytest` 多 15 个 skip。本次从上一版 `deploy/bundle.tgz`
   按字节恢复（30 文件，未改内容），并给 `build_bundle.py` 加 `AGENT_EVAL_ROOT` 与
   缺夹具默认 fail-closed（`--allow-missing-eval` 才放行）。
