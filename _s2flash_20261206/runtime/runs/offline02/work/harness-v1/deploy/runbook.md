# 运维手册（runbook）

> 适用范围：`gov-api`（API）+ `gov-web`（UI，`--engine dsh`） + 离线包（M7-b / WP13-B2b2）。
> **Pacer 与 vLLM 不归本手册管理**，尤其 Pacer 耐久跑期间不得重启/改配置；6017 模型引擎也不由本手册启停。

## 1. 安装

```bash
sha256sum -c bundle/checksums.txt          # 包完整性（离线）
sudo ./install.sh --target /opt/gov --verify
```

`install.sh` 会自动：建 venv → 离线装 wheel（`--no-index`）→ 铺 tree（含 `dsh/`、`mcp/`）
→ 部署 DSH 隔离 home（`dsh/setup_home.py --home <app>/harness-v1/dsh/dsh-home`）
→ 有 `/etc/systemd/system` 写权限时装 `systemd/*.service`。

然后装 DSH 本体（**不在包内**，约 1.08 GB 的独立离线 payload）：

```bash
sudo ./install_dsh.sh --payload /root/offline/dsh-0.2.2-rc.5-linux-x64.tar.gz \
                      --target /opt/deepseek-harness --env-file /etc/gov/gov.env
```

验收：`/opt/gov/verify-report.json` 的 `passed=true`，**12 项全 PASS**（`--skip-pytest` 时 11 项）。
其中 `dsh_runtime` 必须是 **`0.2.2-rc.5`**；`dsh_home` 必须 `ok=True`；`mcp_server` 必须是 **1.27.0**。

## 2. 启动 / 停止 / 状态

```bash
# 顺序：先 6017 模型引擎（不归本手册管）→ 再 gov-api / gov-web
sudo systemctl start gov-api gov-web
sudo systemctl status gov-api gov-web --no-pager
curl -fsS http://127.0.0.1:8080/v1/healthz
curl -fsS http://127.0.0.1:3082/ > /dev/null
journalctl -u gov-api -n 200 --no-pager
journalctl -u gov-web -n 200 --no-pager
```

- `gov-api`：监听前跑**供应链闸门**（`GOV_DSH_PROFILE` = patch 文件路径 + `GOV_SUPPLY_ALLOWLIST`），违规 exit 2、不监听。
- `gov-web`：`--engine dsh`，profile 名来自 `GOV_DSH_PROFILE_NAME=biz`；
  6017 `/health` 非 200 时**拒绝启动**（不假装模型在线）。**不要把 `GOV_DSH_PROFILE` 当 profile 名**。

## 3. 升级

1. 用新 bundle 覆盖 `deploy/bundle/`（或换整个 deploy 目录）；
2. `sha256sum -c bundle/checksums.txt`；
3. `sudo ./install.sh --target /opt/gov --verify`（自动备份上一版到 `/opt/gov/backup/app`）；
4. `sudo cp deploy/systemd/gov-*.service /etc/systemd/system/ && sudo systemctl daemon-reload`（单元有变更时）；
5. `sudo systemctl restart gov-api gov-web`；
6. 冒烟：两个 healthz + 一次只读工具调用 + `verify-report.json` 的 `dsh_runtime` 仍是 rc.5。

> DSH 本体**不随 bundle 升级**：版本冻结 `0.2.2-rc.5`（ADR 0001）。换 DSH 版本必须过评测门禁 + 回滚演练。

## 4. 回滚（≤5 分钟）

```bash
sudo ./install.sh --target /opt/gov --rollback
sudo systemctl restart gov-api gov-web
cat /opt/gov/install-info.json      # 版本与 manifest sha256 应回到上一版
```
> venv 不回滚；若失败由 wheel 版本变化引起，需回滚 bundle 后重建 venv（`rm -rf /opt/gov/venv` 再 `install.sh`）。
> **回滚会一并恢复 `app/harness-v1/dsh/dsh-home`**：会话证据若落在 `dsh-home/sessions`，会回到备份时状态。
> 生产建议 `GOV_DSH_SESSION_ROOT=/var/lib/gov/dsh-sessions`（`gov-web.service` 的默认），会话证据就不在 `app/` 内。

## 5. 常见失败

| 症状 | 排查 | 处置 |
|---|---|---|
| 启动即退出，日志含 `REFUSING TO START: GOV_API_KEYS is empty` | `/etc/gov/gov.env` 未配 | 填 `GOV_API_KEYS`，`systemctl restart gov-api` |
| `gov-web` 报 `6017 /health is not 200` | 模型引擎/隧道没起 | 先起 6017（不归本手册管）；**不要**改成 `--engine fixture` 冒充产品路径 |
| `gov-web` 报 `DSH profile missing` | `dsh-home` 没部署或 `GOV_DSH_PROFILE_NAME` 指错 | `sudo -u gov /opt/gov/venv/bin/python /opt/gov/app/harness-v1/dsh/setup_home.py --home /opt/gov/app/harness-v1/dsh/dsh-home` |
| `verify_install.py` 的 `dsh_runtime` FAIL | 没装 DSH 本体 / 版本不对 / `GOV_DSH_EXE`、`GOV_DSH_CLI` 没设 | 按 `deploy/dsh-runtime/README.md` 装 rc.5 payload；脚本会回显 `rc` 与原始输出 |
| `mcp_server` FAIL（`import mcp` 失败或版本不是 1.27.0） | wheel 没进包 / venv 有别的 mcp 版本 | 重新 `build_bundle.py` 并重装；不要手工 `pip install` 联网补 |
| `dsh_home` FAIL（`ok=False`） | home 被改过（profile/插件/派生策略漂移） | 重跑 `setup_home.py --check` 看 `drift` 项，再跑一次不带 `--check` 的部署 |
| `install.sh` 报 `python >= 3.11 required` | 系统 python 太旧 | 指定 `--python /usr/bin/python3.11` |
| `pip install --no-index` 报找不到包（含 `mcp` / `pywin32` / `cryptography`） | wheels 缺失/被裁剪 | 重新 `build_bundle.py`，校验 `manifest.json` 的 `components.wheels` |
| `verify_install.py` 的 `gate_regression` FAIL | 策略或回归用例被改 | 对比 `install-info.json.manifest_sha256`；必要时 `--rollback` |
| `pytest` 用例因 node 缺失失败 | 跑了交叉校验类用例 | 见 `verify-report.json.excluded`；装 Node ≥20 或忽略该项 |
| healthz 200 但调用 403 | 主体角色/密级不匹配 | 查 `audit.jsonl` 的 `matched_rule`，改 `GOV_API_KEYS` 声明 |

## 6. 日志与审计

| 数据 | 位置 |
|---|---|
| API 服务日志 | `journalctl -u gov-api` |
| Web/UI 服务日志 | `journalctl -u gov-web` |
| 审计（hash 链） | `$GOV_STATE_DIR/audit.jsonl`（只追加，勿手工编辑） |
| 工具调用轨迹 | `$GOV_STATE_DIR/trajectory.jsonl` |
| 死信 | `$GOV_STATE_DIR/state.db` 的 `dead_letters` 表；`python -m gov_harness.cli dead-letters list` |
| DSH 会话 JSONL | `$GOV_DSH_SESSION_ROOT`（`gov-web.service` 默认 `/var/lib/gov/dsh-sessions`）下 `**/session-<id>/session.v4.jsonl` |
| DSH 运行证据 | `<GOV_SCENARIO_RUN_ROOT>/dsh/<label>/`（`prompt.txt` / `events.jsonl` / `stderr.log` / `meta.json`） |
| 安装记录 | `/opt/gov/install-info.json`、`/opt/gov/verify-report.json`、`/opt/gov/dsh-setup.json` |

**审计链校验**：`python - <<'PY'` 里用 `gov_harness.audit.AuditLog(...).verify_chain()`，返回 `(True, None)` 才算完整；篡改会给出首个断点 seq。

## 7. 变更纪律

- **不碰 Pacer**：非本机负责；耐久跑期间禁止重启/改配置。
- **不改 `GOV_API_DEV_SUBJECT`**：生产必须关闭。
- **不改 DSH 版本**：`0.2.2-rc.5` 冻结；升级走评测门禁 + 回滚演练（ADR 0001）。
- **不混用两个 profile 变量**：`GOV_DSH_PROFILE_NAME`（名）给业务进程，`GOV_DSH_PROFILE`（patch 文件路径）只给供应链闸门。
- **策略变更走版本**：改 `policy.yaml` → `compile_json.py`/`compile_rego.py` → 记新 `policy_fingerprint` → 过 `eval/gate.py` 门禁 → 再发布；`dsh/policy.dsh.rules.json` 由 `setup_home.py` 派生，不手改。
