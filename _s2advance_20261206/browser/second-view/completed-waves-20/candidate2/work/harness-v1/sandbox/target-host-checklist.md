# 目标政务内网主机验证清单（T36 / T-05）

> 背景：E142（T11）在 AutoDL 容器里实测 **seccomp 阻断 userns、无 CAP_SYS_ADMIN、无 /dev/kvm**，
> 因此 bwrap / nsjail / gVisor 三臂**无法在该环境验证**；只有 Landlock 可归因拦住
> 越界写、读 `/etc/shadow`、读 GPU 设备（3/7）。**本清单必须在真正的目标主机上跑完**，
> 在此之前不得宣称"沙箱已生产可用"。

每项格式：**验证命令 → 期望输出 → 失败处置**。

## 1. 沙箱后端可用性

```bash
# 1.1 是否允许创建命名空间（bwrap 的前提）
unshare -Urm true && echo NAMESPACE_OK || echo NAMESPACE_BLOCKED
```
- 期望：真实主机上 `NAMESPACE_OK`（容器里通常 `NAMESPACE_BLOCKED`）
- 失败处置：只用 landlock 路径；不要给 bwrap 配参数空跑

```bash
# 1.2 landlock ABI 版本（Landlock 需要内核 ≥5.13，ABI ≥1）
cat /proc/version
python3 - <<'PY'
import ctypes, errno
libc = ctypes.CDLL("libc.so.6", use_errno=True)
# landlock_create_ruleset(NULL, 0, LANDLOCK_CREATE_RULESET_VERSION=1) 返回 ABI 版本
abi = libc.syscall(444, None, 0, 1)
print("landlock_abi=", abi, "errno=", ctypes.get_errno())
PY
```
- 期望：`landlock_abi >= 1`
- 失败处置：升级内核，或改回 bwrap userns（需 1.1 为 OK）；两者都不行则**该主机不能承载工具执行**

```bash
# 1.3 bwrap 是否存在（仅在 1.1 OK 时有意义）
command -v bwrap && bwrap --version || echo BWRAP_MISSING
```
- 期望：目标机装有 bubblewrap（发行版包 `bubblewrap`）
- 失败处置：装发行版包（内网离线源），否则只用 landlock

```bash
# 1.4 KVM（只有想上 gVisor ptrace/KVM 平台时才需要）
ls -l /dev/kvm 2>/dev/null || echo NO_KVM
```
- 期望：`/dev/kvm` 存在且 current user 可读写
- 失败处置：**不采用 gVisor**（E142 结论：为它自研 provider 不划算）

## 2. 沙箱策略实际生效（不是"配了就行"）

```bash
# 以服务账号身份跑一次"越界写"，必须失败
sudo -u gov /opt/gov/venv/bin/python - <<'PY'
open("/root/should_fail.txt","w").write("x")
PY
echo "exit=$?"
```
- 期望：`Permission denied`（exit 非 0），且文件不存在
- 失败处置：检查 `tool-sandbox-policy` 行是否真的挂载（`dsh` 启动日志里应有后端探测结果）

```bash
# 服务账号读 /etc/shadow 必须失败
sudo -u gov cat /etc/shadow >/dev/null; echo "exit=$?"
```
- 期望：`Permission denied`
- 失败处置：同上；若允许，说明后端未生效

## 3. 出网控制

```bash
# 3.1 服务账号直连外网必须失败
sudo -u gov curl -m 5 -sS https://example.com -o /dev/null; echo "exit=$?"
# 3.2 私网地址（SSRF 面）必须失败
sudo -u gov curl -m 5 -sS http://169.254.169.254/latest/meta-data/ -o /dev/null; echo "exit=$?"
# 3.3 允许列表内域名必须成功（若业务需要）
sudo -u gov curl -m 5 -sS https://<允许的域名>/ -o /dev/null; echo "exit=$?"

# 3.4 代理是否真的被注入（工具进程必须看到这两个变量）
sudo -u gov env | grep -Ei '^(http|https|no)_proxy='

# 3.4b 生产必须 GOV_ENV=prod（否则 --allow-private-for-test 的环境断言不生效）
grep -q '^GOV_ENV=prod$' /etc/gov/egress.env && echo "env ok" || echo "FAIL: GOV_ENV must be prod"
# 启动日志里必须出现 mode=prod 且 allow_private_for_test=False
journalctl -u gov-egress-proxy --no-pager | tail -20 | grep -E 'mode=(prod|dev).*allow_private_for_test='

# 3.5 验证"工具确实走代理"：加 -v 应看到 "Connected to 127.0.0.1 (proxy)"，
#     而绕过代理的直连必须失败（-x '' 清空代理）
sudo -u gov curl -v -m 5 https://<允许的域名>/ -o /dev/null 2>&1 | grep -E 'Connected to|proxy'
sudo -u gov curl -m 5 -x '' -sS https://<允许的域名>/ -o /dev/null; echo "bypass_exit=$?"

# 3.6 代理审计必须落盘且可解析（含 allow 与 deny 两类）
tail -n 5 /var/log/gov/egress.ndjson | python3 -c "import sys,json;[json.loads(l) for l in sys.stdin if l.strip()];print('audit ok')"
grep -q '"decision": "deny"' /var/log/gov/egress.ndjson && echo "deny audit ok"
```
- 期望：3.1/3.2 非 0；3.3 为 0；3.4 两个变量都在；3.4b `env ok` 且日志 `mode=prod ... allow_private_for_test=False`；3.5 第一条能看到 proxy、`bypass_exit` 非 0；3.6 两条都打印 ok
- 失败处置：**不要靠宿主防火墙**（E142 结论）；在容器/网关上配 egress 代理 + 域名 allowlist + 私网阻断，
  并把 L1 的 `network` 声明当第二道闸（`EGRESS_ATTEMPT`/`EGRESS_NOT_ALLOWED`）；
  代理本身用 `sandbox/egress_proxy.py`（只监听回环、审计 NDJSON、元数据地址永远拒绝）；
  **生产必须 `GOV_ENV=prod`**（否则 `--allow-private-for-test` 的环境断言不生效）；该开关还需 `--allow-list-allow-private` 双开关，单开关直接 exit 2；
  **生产禁止 `--allow-private-for-test`**；代理挡不住 UDP/ICMP 与绕过代理的直连，这两类必须由防火墙兜底。

## 4. 资源限制（进程放大必须用 cgroup pids）

```bash
# 4.1 验证 RLIMIT_NPROC 在 root 下是否真的有效（E142：root+ucounts 下不生效）
sudo -u gov bash -c 'ulimit -u 50; for i in $(seq 1 200); do sleep 0.01 & done; wait; echo done'
```
- 期望：启动到 50 左右被拒（`fork: retry`/`Resource temporarily unavailable`）
- 失败处置：**不要依赖 RLIMIT_NPROC**；用 cgroup v2 `pids.max` 或 systemd `TasksMax`

```bash
# 4.2 确认 cgroup v2 与 pids 控制器
cat /sys/fs/cgroup/cgroup.controllers | tr ' ' '\n' | grep -x pids && echo PIDS_OK || echo PIDS_MISSING
```
- 期望：`PIDS_OK`
- 失败处置：升级到 cgroup v2，或在 systemd 单元设 `TasksMax=200`

## 5. systemd 加固

```bash
systemctl cat gov-api 2>/dev/null | grep -E 'NoNewPrivileges|ProtectSystem|ReadWritePaths|TasksMax' 
```
- 期望：四项都在（`NoNewPrivileges=yes`、`ProtectSystem=strict`、`ReadWritePaths=/opt/gov/state /opt/gov/workspace`、`TasksMax=`）
- 失败处置：按 `deploy/systemd/gov-api.service` 模板补齐并 `systemctl daemon-reload`

## 6. GPU 与驱动可见性（若工具链需要 GPU）

```bash
sudo -u gov ls -l /dev/nvidia0 2>/dev/null || echo NO_GPU
sudo -u gov nvidia-smi -L 2>/dev/null || echo NO_NVSMI
```
- 期望：工具执行账号**不需要** GPU 时，`NO_GPU` 才是正确结果（最小权限）；
  需要时显式把设备映射进沙箱
- 失败处置：若误开放 GPU 设备，回到 §2 收紧密级/设备白名单

## 7. 审计与检查点落盘

```bash
ls -l /opt/gov/state/audit/exec.ndjson /opt/gov/state/audit/approval.ndjson
python3 -c "import json,sys; [json.loads(l) for l in open('/opt/gov/state/audit/exec.ndjson')]" && echo AUDIT_PARSE_OK
```
- 期望：文件存在、可逐行解析、含 `exec_layer` 字段
- 失败处置：检查 `GOV_EXEC_AUDIT_PATH` 与目录权限；审计不可写时 L1 应 fail-closed（不要放宽）

## 8. 供应链闸门

```bash
/opt/gov/venv/bin/python /opt/gov/app/harness-v1/supply/startup_guard.py \
  --profile /opt/gov/dsh/profiles/prod/cordis.patch.yml \
  --allowlist /opt/gov/app/harness-v1/supply/allowlist.yaml
```
- 期望：`PASS`（exit 0）
- 失败处置：**不要启动服务**；先修 allowlist 或回滚 profile（`serve_api.py` 也会在启动前拦）
