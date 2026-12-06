# 离线安装演练记录（2026-11-24，双平台）

> 目的：证明"**不依赖网络**也能装起来并自检通过"，且**包按平台分开**、Windows 包不会被误装到 Linux。

## 0. 构建产物（三套 profile）

| profile | wheels | 体积 | manifest | checksums |
|---|---:|---:|---|---|
| `windows-x86_64` | 29 | 8.4 MB | `manifest.json` | `checksums.txt` |
| `linux-x86_64-cp311` | 29 | 10.7 MB | `manifest-linux-cp311.json` | `checksums-linux-cp311.txt` |
| `linux-x86_64-cp312` | 29 | 10.7 MB | `manifest-linux-cp312.json` | `checksums-linux-cp312.txt` |

- 源码快照 `tree/` 三套共用（含 `agent-eval-v1/runs` 里的两套固定预测集，否则 gate 用例会 skip）。
- **平台隔离证据**：`wheels-linux-cp312/` 里是 `manylinux_2_24/2_28` 等 tag，**无 win/amd64**；`wheels/` 里**无 manylinux**。

## 1. 包完整性（离线可做）

| 平台 | 命令 | 结果 |
|---|---|---|
| Windows | `sha256sum -c checksums.txt` | **232/232 OK** |
| Linux cp312 | `sha256sum -c checksums-linux-cp312.txt` | **242/242 OK** |

## 2. Windows 演练（开发机，Python 3.11.8）

```
.\install.ps1 -Target .\_drill\win -Verify
[install] offline install: pip --no-index --find-links wheels -r requirements.txt
[verify] venv PASS / imports PASS / policy_compile PASS / gate_regression PASS / pytest PASS / policy_fingerprint PASS
[verify] PASS (33.5s)
```
- 安装总计 **52.4 s**；`install-info.platform = windows-x86_64`、`wheels_dir = wheels`；
- `pytest`：**394 passed, 3 skipped**（3 条 `test_context_probes` 需要 A3 证据，不入包，见 §5）。

## 3. Linux 真实演练（AutoDL 服务器，Python **3.12.3**）

上传：`tar -czf bundle.tgz bundle install.sh verify_install.py` → `scp` → `tar -xzf`（28.4 MB）。

```
# 完整性
cd bundle && sha256sum -c checksums-linux-cp312.txt      # 242 OK

# 安装（真实 Linux，无网络）
bash install.sh --bundle ./bundle --target ./install \
     --python /root/miniconda3/bin/python --offline --verify
[install] preflight ok: python 3.12 (cp312), platform linux-x86_64, wheels wheels-linux-cp312, free 24816 MB
[install] creating venv: .../install/venv
[install] offline install: pip --no-index --find-links wheels -r requirements.txt
[install] tree copied -> .../install/app
[install] install-info written
[verify] venv: PASS
[verify] imports: PASS
[verify] policy_compile: PASS
[verify] gate_regression: PASS
[verify] pytest: PASS
[verify] policy_fingerprint: PASS
[verify] PASS (21.9s)
[install] install done: .../install (offline, verify=1)
```
- 全新安装总计 **28.7 s**（含建 venv），自检 **21.9 s**；
- `install-info.platform = linux-x86_64`、`python_tag = cp312`、`wheels_dir = wheels-linux-cp312`；
- 同一套 `verify-report.json`：`passed=True`，6 项全 PASS；
- `pytest`：**394 passed, 3 skipped**（Python **3.12** 上同样通过 —— 跨版本验证）。

## 4. 平台断言（Windows 包装到 Linux 必须明确拒绝）

```
bash install.sh --bundle ./winonly --target ./reject-test --python /root/miniconda3/bin/python --offline
[install] FAIL: REFUSING: bundle platform is 'windows-x86_64', not linux-x86_64.
           Windows bundle cannot be installed on Linux; rebuild with:
           python build_bundle.py --profiles linux --linux-pythons 312
REFUSAL_RC=1   NO_INSTALL_DIR(good)
```
- 退出码 **1**、错误信息明确、**不创建目标目录**（平台断言发生在任何写操作之前）；
- 反向同理：`install.ps1` 读到 `platform=linux-*` 会拒绝。

## 5. 3 个 skip 的原因（不是失败）

`test_context_probes.py` 的 3 条用例需要 **A3 运行证据**（`spike/` 与 `runs/h0-*`），属实验产物、**有意不入离线包**；其余 394 条全过，`verify_install.py` 判 PASS。

## 6. 演练中修掉的 6 个真 bug

1. `compile_json.py` **无 `--check`** → 改为临时生成 + 归一化比对；
2. `install-info.json` 带 **BOM** → `UTF8Encoding($false)`，verify 用 `utf-8-sig`；
3. **`checksums.txt` CRLF** → Linux `sha256sum -c` 全线失败 → 改 `newline="\n"`；
4. `install.sh` 的 **`ERR` trap 覆盖不到 `die`** → 改 `EXIT` trap；
5. **换行归一化**：Linux 上 `policy.rules.json` 生成物是 LF、包内是 CRLF → `policy_compile` 误判 FAIL → verify 改为按**行尾归一化**后比对（Windows/Linux 双向一致）；
6. **`agent-eval-v1/runs` 被排除** → 打包器用绝对路径判断排除项，把评测夹具一起排掉 → 改为按**相对路径**判断，并对 `agent-eval-v1` 保留 `runs/`。

## 7. 未验证 / 边界

- **`linux-x86_64-cp311` profile 未在真实 Linux 上演练**（服务器只有 3.12）：cp312 已实测；cp311 仅验证了 wheel 解析与 checksums。目标机 Python 版本必须与所选 profile 的 `python_tag` 一致，否则 `install.sh` 会明确报"no Linux bundle for python X.Y"。
- 未启 systemd：本机是无 systemd 的容器；`gov-api.service` 只做静态检查（字段与 `ReadWritePermissions`/`ProtectSystem` 符合最小权限惯例），未 `systemctl` 实跑。
- 演练目标目录已删除；远端保留 `/root/autodl-tmp/gov-deploy-drill/`（约 31 MB bundle + 安装目录）供复跑。
