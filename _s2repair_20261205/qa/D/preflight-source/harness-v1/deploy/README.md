# 离线部署包（M7-b + WP13-B2b2）

> 目标：**断网、干净 Linux 服务器**上按文档装起来、装完可自检、失败可回滚。
> 包内含 Python 侧（控制面/工具/上下文/评测/训练记录）+ 全部 wheel + 评测夹具
> + **DSH 接线（`dsh/`）与业务 MCP server（`mcp/`）**；
> **不含**模型权重、CUDA 驱动、**DSH 本体**（约 1.08 GB，独立离线 payload，见 §5）、Pacer。

## 1. 包内容

| 路径 | 内容 |
|---|---|
| `bundle/wheels/` | **Windows x86_64 / CPython 3.11** 的 40 个 wheel（19.8 MB；含 `mcp-1.27.0` 及其传递依赖） |
| `bundle/wheels-linux-cp311/` / `wheels-linux-cp312/` | **Linux x86_64** 的 manylinux wheel（各 39 个，各 16.1 MB） |
| `bundle/manifest.json` / `manifest-linux-cpXXX.json` | 每 profile 一份；含 `platform`、`python_tag`、`wheels_dir`、每文件 sha256 |
| `bundle/checksums*.txt` | 每 profile 一份，**LF** 写出，`sha256sum -c` 兼容 |
| `bundle/tree/harness-v1/` | 源码快照：`src/ api/ authz/ review/ scenarios/ web/ context/ eval/ obs/ training/ policy/ plugins/ scripts/ tests/ supply/ dsh/ mcp/` + `pytest.ini` + 契约文档 `00`–`10`（`deploy/` 内含 `serve_api.py`、`gov.env.example`、`install_dsh.*`、`dsh-runtime/README.md`、systemd 单元，供 systemd `ExecStart` 直接使用） |
| `bundle/tree/agent-eval-v1/` | 评测夹具（110 题题集 + 两套固定预测集 `runs/*/raw.jsonl`） |
| `bundle/requirements.txt` | 安装用顶层依赖（自包含，含 `mcp==1.27.0`） |
| `install.sh` / `install.ps1` | 安装 / 校验 / 回滚；**按 manifest 的 `platform` 断言，装错平台直接拒绝**；装完自动部署 DSH 隔离 home |
| `verify_install.py` | 装后自检（12 项：venv/imports/策略编译/门禁回归/pytest/指纹/authz/**dsh_files**/**dsh_home**/**dsh_profile**/**mcp_server**/**dsh_runtime**；`--skip-pytest` 时 11 项） |
| `serve_api.py` | API 进程入口（systemd 用） |
| `install_dsh.ps1` / `install_dsh.sh` | **DSH 离线 payload** 安装 + rc.5 校验（本包不含 DSH 本体，见 §5） |
| `dsh-runtime/README.md` | 离线 payload 的口径、打包方法、已知边界 |
| `systemd/gov-api.service` | API 单元（`NoNewPrivileges` / `ProtectSystem=strict` / `ReadWritePaths`） |
| `systemd/gov-web.service` | **Web/UI 单元**（`--engine dsh`，注入 `GOV_DSH_*` 与 `GOV_DSH_PROFILE_NAME=biz`） |
| `systemd/gov-opa.service` | **可选** OPA sidecar（默认不启用） |
| `README.md` / `runbook.md` | 本文件 / 运维手册 |
| `evidence/drill/`、`evidence/drill-linux/` | 两平台演练证据 |

> **启动前强制闸门（供应链准入）**：`serve_api.py` 在**监听端口之前**调用
> `supply.startup_guard.guard_or_raise(GOV_DSH_PROFILE, GOV_SUPPLY_ALLOWLIST[, GOV_SUPPLY_SNAPSHOT])`；
> 未授权 MCP server / 脚本哈希漂移 / 工具描述漂移 → **exit 2，不监听**。
> 两个 env 必须配置（见 `gov.env.example`），缺失同样 fail-closed。

## 2. 安装（Linux）

```bash
# 0) 校验包完整性（离线可做，只需 sha256sum）
#    按目标机 Python 版本选一套（cp311 或 cp312；不支持则 install.sh 会明确拒绝）
sha256sum -c bundle/checksums-linux-cp312.txt

# 1) 安装 + 自检（自检可用 --skip-pytest 走快速模式）
#    会自动：建 venv → 离线装 wheel → 铺 tree → 部署 dsh-home（setup_home）→ 装 systemd 单元（有权限才装）
sudo ./install.sh --target /opt/gov --python /usr/bin/python3.12 --verify
# 快速模式：sudo ./install.sh --target /opt/gov --python /usr/bin/python3.12 --verify --skip-pytest

# 2) DSH 本体（**运行期依赖，不在本包内**）：用离线 payload 装并校验 rc.5
#    没有 payload 时脚本会打印获取步骤并以退出码 2 结束（不伪造安装成功）
sudo ./install_dsh.sh --payload /root/offline/dsh-0.2.2-rc.5-linux-x64.tar.gz \
                      --target /opt/deepseek-harness --env-file /etc/gov/gov.env

# 3) 配置（必须）
sudo install -d -m 0750 /etc/gov /var/lib/gov /var/log/gov
sudo install -m 0640 deploy/gov.env.example /etc/gov/gov.env
sudo "$EDITOR" /etc/gov/gov.env        # 填 GOV_API_KEYS（JSON: key -> {roles,clearance,...}）
                                       # 确认 GOV_DSH_PROFILE_NAME=biz、GOV_DSH_PROFILE=<supply gate 的 patch 路径>
sudo chown -R gov:gov /etc/gov /var/lib/gov /var/log/gov

# 4) 单元（install.sh 有 /etc/systemd/system 写权限时已装；否则手工）
sudo cp deploy/systemd/gov-api.service deploy/systemd/gov-web.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now gov-api
sudo systemctl enable --now gov-web
curl -fsS http://127.0.0.1:8080/v1/healthz
curl -fsS http://127.0.0.1:3082/ > /dev/null   # Web/UI（--engine dsh）
```

> **启动顺序**：先起 6017 模型引擎，再起 `gov-web`（`--engine dsh` 时 6017 `/health` 非 200
> 会**拒绝启动**，不假装模型在线）；`gov-api` 的启动前闸门是供应链准入（§1 末）。

Windows 开发机演练：

```powershell
.\install.ps1 -Target C:\gov\harness -Verify            # 全量自检
.\install.ps1 -Target C:\gov\harness -Verify -SkipPytest # 快速自检
.\install_dsh.ps1 -Payload D:\offline\dsh-0.2.2-rc.5-win-x64.zip -Target C:\gov\deepseek-harness
```

> **平台断言**：`install.sh` 只接受 `platform=linux-x86_64` 的 manifest，`install.ps1` 只接受 `windows-*`；
> 装错平台会在**任何写操作之前**以退出码 1 拒绝，并提示重新构建。

## 3. 升级 / 回滚（≤5 分钟）

```bash
# 升级：换包后重跑同一命令（自动备份上一版到 <target>/backup/app）
sudo ./install.sh --target /opt/gov --verify

# 回滚：恢复上一版 app 与 install-info（venv 保留）
sudo ./install.sh --target /opt/gov --rollback
sudo systemctl restart gov-api
```

## 4. 自检口径

`verify_install.py` 的 12 项（`--skip-pytest` 时 11 项；每项的 PASS/FAIL 与 detail 都在
`<target>/verify-report.json` 的 `checks[]` 里，本节与代码同源）：

1. `venv`：`<target>/venv` 里的 python 存在；
2. `imports`：`gov_harness / api.app / context.assembler / eval.gate / obs.trace_tree / training.dataset / authz / supply.startup_guard` 可导入；
3. `policy_compile`：`policy/compile_json.py`（生成后按行尾归一化比对）与 `compile_rego.py --check`；
4. `gate_regression`：`eval/gate.py --suite regression` → `N/N` 全过（条数动态解析）；
5. `pytest`：`harness-v1/tests` 全量（无 GPU 依赖；`--skip-pytest` 时跳过该项）；
6. `policy_fingerprint`：策略指纹可复算；
7. `authz`：签发并校验一枚 HS256 令牌（身份链路可用）；
8. `dsh_files`：`dsh/{__init__,setup_home,run_task}.py`、`dsh/profile/cordis.patch.yml`、
   `dsh/policy.dsh.rules.json`、`mcp/business_server.py` 都在包里；
9. `dsh_home`：`dsh/setup_home.py --check --home <app>/harness-v1/dsh/dsh-home` → `ok=True`（无漂移）；
10. `dsh_profile`：`dsh-home/profiles/biz` 存在，且 home 副本与 `dsh/profile/cordis.patch.yml` **逐字节一致**；
11. `mcp_server`：`mcp/business_server.py` 可 `py_compile`，且 `import mcp` 的版本 **== 1.27.0**；
12. `dsh_runtime`：解析到 DSH 本体并 `--version` **精确等于 `0.2.2-rc.5`**。

> 第 12 项**缺失或版本不对都是 FAIL，不是 SKIP**：DSH 是产品唯一运行时（ADR 0001），
> "装了但版本不对"必须在装完就暴露。解析口径：`GOV_DSH_EXE`/`DSH_EXE` → 标准安装候选
> （与 `dsh/run_task.py` 同一套候选），CLI 用 `GOV_DSH_CLI`/`DSH_CLI` 或由 exe 安装根派生。

**排除项**：需要 Node 运行时的插件镜像/交叉校验用例（离线 Python 包不含 node），排除项写在 `verify-report.json.excluded`。生产机若要跑交叉校验，另装 Node ≥20。

## 5. DSH 是运行期依赖（本体走独立离线 payload）

包内**已含** DSH 的 Python 接线与业务 MCP server；**不含** DSH 本体。

| 组件 | 状态 | 说明 |
|---|---|---|
| `dsh/`（Python 接线） | **已入包** | `run_task.py`（唯一启动入口）、`setup_home.py`（幂等部署隔离 home）、`profile/cordis.patch.yml`（profile 模板）、`policy.dsh.rules.json`（派生策略）、`README.md` |
| `mcp/business_server.py` | **已入包** | 业务 MCP server（`mcp==1.27.0` 已进入 wheel 集，安装期 `--no-index`） |
| `dsh/dsh-home/`（隔离 home 的运行期状态） | **不入包** | sessions / storages / node_modules 属运行期数据；安装脚本用 `setup_home.py --home <app>/harness-v1/dsh/dsh-home` 现场生成 |
| **DSH 本体** | **不在包内（约 1.08 GB）** | 用 `deploy/install_dsh.sh` / `install_dsh.ps1` 从离线 payload 安装并**校验 `0.2.2-rc.5`**；口径见 `deploy/dsh-runtime/README.md` |
| **模型权重** | 不在包内 | `Qwen3-30B-A3B-Instruct-2507-AWQ-4bit`（约 18 GB），由模型交付流程单独落盘并校验 sha256 |
| **vLLM / CUDA / 驱动** | 不在包内 | 属运行时线（`start_moe.sh`），本包不管理；6017 未就绪时 `gov-web` 拒绝启动 |
| **Pacer** | 不在包内 | 属调度线，**本包不管理、不启停**（耐久跑期间尤其不得触碰） |
| 外部 OPA 二进制 | 可选 | 启用时自行 vendor 并校验 sha256 |
| Node 运行时 | 仅插件镜像/交叉校验需要 | DSH 本体自带 Node 运行时（`resources/runtime`），与本包的"不含 node"不冲突 |

## 6. 已知边界

- **历史演练（旧包，2026-11-24 `m7-release-1`，不是当前包）**：两平台做过真实离线演练（全程 `pip --no-index`）：
  - Windows 10/11 + Python 3.11.8：安装 52.8 s、自检 33.8 s、6/6 PASS、`pytest 394 passed + 3 skipped`；
  - **Linux（AutoDL，Python 3.12.3）**：安装 28.7 s、自检 21.9 s、6/6 PASS、`pytest 394 passed + 3 skipped`；
  - 记录见 `evidence/drill/drill-log.md` 与 `evidence/drill-linux/`；那时自检只有 6 项（venv/imports/policy/gate/pytest/指纹）。
  - 这些数字**只对 2026-11-24 的包成立**，不能当成本包的证据（与 §9 的 12 项口径不是同一回事）。
- **当前 B1 包（WP13-B2b2，2026-12-01）的验证状态**：
  - **已验**：Windows `install.ps1 -Target <临时目录> -Verify -SkipPytest` → **11/11 PASS**
    （`dsh_runtime=0.2.2-rc.5`、`mcp_server=1.27.0`、`dsh_home ok=True`），见 §9 与 `evidence/b2b2-windows/`；
    开发仓 `pytest tests -q` → **965 passed / 0 failed / 0 skipped**。
  - **未实跑**：Linux（`install.sh --verify`）、systemd（`gov-api` / `gov-web` / `gov-opa` 三个 unit）、
    `install_dsh.sh`（Linux DSH 离线 payload）——本机无 Linux / 无 systemd / 无可用 bash，只做静态审查。
  - `deploy/bundle.tgz` **已按当前 `deploy/bundle/` 重打包**（条目仍为 `bundle/...`，与旧布局一致）。
- **`linux-x86_64-cp311` profile 未在真实 Linux 上演练**（服务器只有 3.12）：cp312 已实测；cp311 仅验证 wheel 解析与 checksums。目标机 Python 版本必须与所选 profile 的 `python_tag` 一致。
- 3 个 skip 是 `test_context_probes` 需要 A3 运行证据（实验产物，有意不入包），不是失败。
- `checksums*.txt` / `manifest*.json` 以 **LF** 写出，保证 Linux `sha256sum -c` 可用。
- `policy_compile` 判定：`compile_json.py` 生成到临时文件后**按行尾归一化**比对（Windows/Linux 双向一致），`compile_rego.py --check` 直接用其自带校验。
- 备份只覆盖 `app/` 与 `install-info.json`，**不含 venv**；回滚不重建 venv（wheel 版本变了才需要重建）。
- **回滚会连 `dsh/dsh-home` 一起回滚**（它在 `app/harness-v1/dsh/` 下）：会话证据（`sessions/`）会回到备份时的状态。
  生产机若把 `GOV_DSH_SESSION_ROOT` 指到 `/var/lib/gov/dsh-sessions`（`gov-web.service` 的默认），
  会话证据就不在 `app/` 内，rollback 不影响会话。
- `systemd` 单元**未在 systemd 环境实跑**（本机为无 systemd 的容器），只做静态字段审查；`gov-web.service` 同。
  `install.sh` 只在有 `/etc/systemd/system` 写权限（root 或显式 `GOV_SYSTEMD_UNIT_DIR`）时安装单元。
- **DSH 版本的探测形态在 Linux 上未实测**：脚本按"electron 主程序 + `resources/app.asar/.../cli.js`"调用
  `<exe> --expose-internals <cli.js> --version`（Windows 桌面版 rc.5 实测输出 `0.2.2-rc.5`）。
  Linux payload 布局不同时会**明确 FAIL**，请按 `deploy/dsh-runtime/README.md` §6 手工确认后设 `GOV_DSH_EXE`/`GOV_DSH_CLI`。
- **`mcp` SDK 的 wheel 来源**：构建期 `pip download`（`mcp==1.27.0` 与其传递依赖：
  `httpx-sse / pydantic-settings / pyjwt / cryptography / cffi / pycparser / python-multipart /
  sse-starlette / pywin32(仅 Windows)`），落进三套 `wheels*` 目录并进 manifest/checksums；
  安装期只 `--no-index --find-links <wheels>`。
- **Linux profile 的 wheel 解析方式变了**：`mcp` 的 `pywin32; sys_platform == "win32"` 会被
  `pip download --platform manylinux…` 按宿主平台求值而失败，所以 `build_bundle.py` 改为
  "先在构建机解析闭包 → 再按目标平台 `--no-deps` 下同一组版本"（`WINDOWS_ONLY_DISTS` 里剔掉 pywin32）。

## 7. 运行期目录清单与防漂移（T35）

**运行期必需目录**（缺一即包不可用，`build_bundle.py` 的 `RUNTIME_DIRS` 会自检）：

```
src  api  authz  context  eval  obs  training
policy  plugins  scripts  tests  supply  dsh  mcp
review  scenarios  web
```

**运行期必需文件**（`REQUIRED_TREE_FILES`，目录非空 ≠ 该有的文件在）：

```
dsh/setup_home.py  dsh/run_task.py  dsh/profile/cordis.patch.yml
dsh/policy.dsh.rules.json  dsh/README.md  mcp/business_server.py
review/__init__.py  scenarios/__init__.py  scenarios/dsh_generator.py
scenarios/e2e/fixtures/s2_demo.json  web/index.html
```

> `review/` / `scenarios/` / `web/` 是 WP13-B2b2 **装后自检暴露的既有缺口**：
> `api/scenarios.py`、`mcp/business_server.py`、`scripts/web_server.py` 直接 import 或按路径读它们，
> 但此前的 `RUNTIME_DIRS` 没收录 → 装完 `import api.app` 直接 `ModuleNotFoundError: review`。
> 现在 `tests/test_bundle_manifest.py::test_own_imports_are_packaged` 会把这三个入口文件一起扫描。

**明确不许进包**（`FORBIDDEN_TREE_DIRS`）：`dsh/dsh-home/`（sessions / storages / node_modules）。

**可选目录**（进包便于现场查阅，缺了不影响启动）：`doc/`。

### 7.1 为什么会有这一节

T34 新增 `authz/` 后 `build_bundle.py` 的包含清单忘记同步，结果**打出来的包 `import api.app` 直接 `ModuleNotFoundError: authz`**。
现在有三道保险：

1. **构建期自检**：`build_bundle.py` 打完 tree 后逐个断言运行期目录"存在且非空"、必需文件都在、禁用目录不在，缺一 → **构建失败（exit 2）**，不会产出坏包；
2. **静态导入扫描**：`tests/test_bundle_manifest.py` 解析 `api/app.py`、`api/auth.py`、`deploy/serve_api.py` 的顶层 import，凡是我们自己的包必须都在 `INCLUDE_DIRS`；
3. **装后导入自检**：`verify_install.py` 的第 7 项 `authz` 会**签发并校验一枚 HS256 令牌**，装完即证身份链路可用。

### 7.2 新增一个顶层包时（检查单）

1. 目录加进 `harness-v1/deploy/bundle/build_bundle.py` 的 `RUNTIME_DIRS`（若是运行期数据而非源码，加进 `FORBIDDEN_TREE_DIRS` 或 `EXCLUDE_NAMES`）；
2. 关键文件加进 `REQUIRED_TREE_FILES`；
3. 跑 `python deploy/bundle/build_bundle.py --profiles windows,linux --reuse-wheels`（wheels 没变时不必联网）；
4. 跑 `pytest harness-v1/tests/test_bundle_manifest.py -q`（应全过）；
5. 三套 `checksums*.txt` 都会增长，确认 `sha256` 自校验通过；
6. 两平台各做一次 `install --verify`，确认 **12/12 PASS**（本机只有 Windows，Linux 侧至少跑 cp312）。

### 7.3 装完之后怎么调用我们的包

安装脚本会在 venv 的 `site-packages` 写一个 `gov-harness.pth`，把 `app/harness-v1` 与 `app/harness-v1/src` 加进 `sys.path`。
因此装好的机器上不需要设 `PYTHONPATH` 就能：

```bash
/opt/gov/venv/bin/python -c "import authz, api.app, gov_harness; print('ok')"
```

`deploy/serve_api.py` 自身也会 bootstrap 路径，systemd 启动不依赖 `.pth`。

## 8. 发布溯源与重建触发（T37）

每次发布包都带一份 **`deploy/bundle/BUILD-PROVENANCE.json`**，拿到包的人不用解包就能核对：

- `generated_at` / `builder_python` / `builder_platform`——谁在什么环境构建的；
- `full_download`——本次是否**完整 `pip download`**（不是 `--reuse-wheels`）；
- `requirements_sha256`——依赖清单指纹；
- `tree_files` / `tree_fingerprint`——源码快照规模与指纹（两次构建同源即可比对）；
- `profiles`——三套 profile 各自的 wheel 清单（`name` / `version` / `sha256` / `size`）。

### 8.1 必须重建的触发条件

| 变更 | 是否需要重建 | 说明 |
|---|---|---|
| `policy/`（`policy.yaml` / `tools.yaml` / 编译产物） | **是** | 策略与 egress 声明随包发布 |
| `plugins/`（L1/L2 判定与护栏） | **是** | 判定行为随包发布 |
| `src/`、`api/`、`authz/`、`supply/`、`context/`、`eval/`、`obs/`、`training/` | **是** | 任一运行期代码变更 |
| `dsh/`、`mcp/`（含 `dsh/profile/cordis.patch.yml`、`mcp/business_server.py`） | **是** | DSH 接线与业务 MCP server 随包发布；`dsh/dsh-home/` 永不入包 |
| `requirements-bundle.in` | **是，且必须完整 `pip download`** | `--reuse-wheels` 会沿用旧 wheels（本轮加 `mcp==1.27.0` 即属此类） |
| `sandbox/`、`doc/` | 是（仅 tree） | 装后自检/现场查阅引用；可复用 wheels |
| 仅 `experiments/`、`spike/`、`runs/` | 否 | 不进包 |

### 8.2 发版前检查单

1. `python deploy/bundle/build_bundle.py`（**不加** `--reuse-wheels`）；
2. 三套 `checksums*` 自校验 0 bad / 0 missing；
3. `BUILD-PROVENANCE.json` 的 `full_download=true` 且三 profile 齐全；
4. Linux 与 Windows 各跑一次 `install --verify`，确认 **12/12 PASS**（`--skip-pytest` 时 11/11）；
5. 在**装好的环境**里验证一次 `dsh_runtime`（`--version` == `0.2.2-rc.5`）与一次 egress 判定（见 §8.3）。

### 8.3 装好后验证 egress 声明强制（T36）

Linux 目标机若无 node，可在任一装了 node 的工作站对**安装目录**执行（只读，不需要起服务）：

```bash
node -e "import('file:///opt/gov/app/harness-v1/plugins/gov-pre-execute/lib/judge.js').then(m=>{
  const p=require('/opt/gov/app/harness-v1/policy/policy.rules.json');
  console.log(m.egressCheck(p,'lab.read_doc',{url:'https://evil.example.com/x'}));
  console.log(m.egressCheck(p,'lab.read_doc',{doc_id:'01_standard_cn.txt'}));
})"
```

期望：第一条 `ok:false, code:'EGRESS_ATTEMPT'`；第二条 `ok:true`。若两条都为 allow，说明包里的 `judge.js`/`policy.rules.json` 是旧版，**不要发版**。

## 9. 发布记录

### wp13-b2b2（2026-12-01，DSH 入包 / mcp 依赖）

| 项 | 值 |
|---|---|
| 变更 | bundle 纳入 `dsh/`、`mcp/`、`review/`、`scenarios/`、`web/`；`requirements-bundle.in` 加 `mcp==1.27.0`；新增 `systemd/gov-web.service`、`install_dsh.*`、`dsh-runtime/`；自检扩到 12 项；`GOV_DSH_PROFILE` / `GOV_DSH_PROFILE_NAME` 拆名 |
| 构建命令 | `python deploy/bundle/build_bundle.py --profiles windows,linux --reuse-wheels` |
| 构建方式 | **复用 wheels + 定向 `pip download` 补 mcp 依赖**（`full_download=false`，不是完整重下） |
| 源码快照 | **428 文件**（`harness-v1` 398 + `agent-eval-v1` 30），`tree_consistent=true`；`tree_fingerprint` 见 `bundle/BUILD-PROVENANCE.json`（**改文档就会变，不要照抄**） |
| wheel | windows **40**（19.8 MB）/ linux-cp311 **39**（16.1 MB）/ linux-cp312 **39**（16.1 MB）；`mcp-1.27.0-py3-none-any.whl` sha256 `5ce1fa816149…` |
| 校验和 | windows **468 条**、linux-cp311 / cp312 各 **467 条**（wheels + tree），逐条 sha256 自校验通过 |
| pytest（开发仓） | `python -m pytest tests -q` → **965 passed / 0 failed / 0 skipped**（本轮两次全量运行：122.09 s / 152.63 s） |
| Windows 装后自检 | `install.ps1 -Target <临时目录> -Verify -SkipPytest` → **11/11 PASS（约 9 s）**，含 `dsh_files` / `dsh_home` / `dsh_profile` / `mcp_server` / `dsh_runtime` |
| DSH 版本 | `dsh_runtime` 实测 **`0.2.2-rc.5`**（本机 `%LOCALAPPDATA%\Programs\DeepSeek Harness`） |
| Linux | **未重做离线演练**（本机无 systemd / 无可用 bash）；`install.sh` 与 `install_dsh.sh` 只做静态审查，cp311 从未在真实 Linux 跑过 |

**本轮修掉的两个发布缺陷**：

1. **装后 `import api.app` 直接 `ModuleNotFoundError: review`**（既有缺口，非本轮引入）：
   `api/scenarios.py`、`mcp/business_server.py`、`scripts/web_server.py` 直接 import `review` / `scenarios`
   或按路径读 `web/`，但这些目录从来不在 `RUNTIME_DIRS` 里。现在三个目录入包，
   且 `tests/test_bundle_manifest.py::test_own_imports_are_packaged` 会把这三个入口文件一起扫描。
2. **同级 `agent-eval-v1/` 被清理后重跑构建会静默丢夹具**：tree 里的 110 题题集与两套固定预测集
   会消失，装后 `pytest` 多出 15 个 skip（`eval/gate` 固定预测集缺失）。本轮从上一版
   `deploy/bundle.tgz` **按字节恢复**夹具（30 文件，未改内容），并给 `build_bundle.py` 加：
   `AGENT_EVAL_ROOT` 源覆盖；夹具缺失时默认 **`return 2`**，只有显式 `--allow-missing-eval` 才放行。

### m7-release-1（2026-11-24）

| 项 | 值 |
|---|---|
| 构建时间 | 2026-11-24 04:22（CST） |
| 构建方式 | **完整 `pip download`**（`full_download=true`） |
| 源码快照 | **308 文件**，`tree_fingerprint=cba090fee8d4…`，`tree_consistent=true` |
| 校验和 | windows / linux-cp311 / linux-cp312 各 **337 条**（29 wheel + 308 tree） |
| Linux cp312 | `install.sh --offline --verify` → **7/7 PASS（32.7 s）**；装后 pytest **594 passed / 15 skipped** |
| Linux cp311 | `install.sh --offline --verify` → **7/7 PASS（32.2 s）**；装后 pytest **594 passed / 15 skipped** |
| Windows | `install.ps1 -Verify` → **7/7 PASS（37.4 s）** |
| 装后 egress 代理 | 从安装目录起（`GOV_ENV=prod`、空 allowlist）→ `mode=prod allow_private_for_test=False`，`GET http://example.com/` → **403**，审计 `not_allowlisted` |
| 装后关键文件 | `sandbox/egress_proxy.py`、`scripts/check_gating.py`、`doc/design/d-gating.md`、`plugins/gov-pre-execute/lib/index.js`（含 G1/G3 实现标记）均在包内 |

**本轮修掉的发布缺陷**：bundle 里 4 个文件 stale、1 个新文件缺失（`sandbox/egress_proxy.py`）。构建器已加 **tree 一致性检查**（`check_tree_consistency`）：逐文件比 sha256 + 检查"应进未进"，**任一不一致直接 `return 2` 不产出包**，并把 `tree_consistent` 写进 provenance。因此 §8 的"重建触发条件"现在由构建期强制，而不是靠人记得。

**15 条 skip 的口径**（装后环境必然 skip、开发仓照跑）：构建期检查 7（`build_bundle.py`/安装脚本不在包内）、A3 实验证据 3、被测 MCP server 源码 3、gating/spike profile 2。
