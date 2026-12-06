# G8 演练证据目录说明

> 本目录是门禁 **G8「应急预案＋一次演练完成」** 的演练证据。
> 人读的结论与时间线在 `gates/G8-演练记录.md`；本目录只放**原始输出与可复跑脚本**。
> 逐文件哈希见 `gates/SHA256SUMS.txt`（覆盖三份文档 + 本目录全部文件）。
> 另有镜像副本 `_g8_evidence_mirror/`（防目录被外部进程删除，见演练记录 §6 F-10）。

## 目录结构

```
G8-evidence/
├── scripts/                          可复跑脚本（7 个）
│   ├── drill-env.ps1                 公共环境（端口/路径/假 key/健康探测）
│   ├── gov-watchdog.ps1              进程看护移植件（对应 systemd Restart=always）
│   ├── run-drill1-crash-selfrestart.ps1  演练 A：崩溃 → 自拉起（3 轮计时）
│   ├── drill2-audit-tamper.py        演练 B：审计链篡改检测（3 用例）
│   ├── tunnel-forwarder.py           隧道转发件本地替身
│   ├── tunnel-supervisor.ps1         隧道看护（对应 RestartSec=5）
│   └── run-drill3-tunnel-recovery.ps1    演练 C：隧道断链 → 恢复（模拟）
├── drill1/                           演练 A 证据
│   ├── drill1-timeline.grace0.log    ★正式运行（3 轮，4981/5013/3786 ms）
│   ├── drill1-timeline.log           21:46 那次运行的失败现场（F-01 原始证据）
│   ├── drill1-timeline.grace20.log   修复尝试与回归（22825 ms，F-01b 原始证据）
│   ├── drill1-watchdog.grace0.log    看护件日志（START/HEALTH-FAIL/RECOVERED）
│   └── state/                        演练用状态目录（api.pid、watchdog.log、api.err.log）
├── drill2/                           演练 B 证据
│   ├── drill2-audit-tamper.json      机读结论（verdict=PASS）
│   ├── drill2-audit-tamper.log       时间线（含每条链 sha256）
│   ├── audit.original.jsonl          好链（后被追加到 6 条）
│   ├── audit.tampered.jsonl          改第 3 行 reason
│   ├── audit.seqtampered.jsonl       改第 2 行 seq
│   └── audit.deleted.jsonl           删第 4 行
└── drill3/                           演练 C 证据（模拟演练）
    ├── drill3-timeline.log           ★正式运行（2 轮，5617/6132 ms）
    ├── tunnel-supervisor.log         看护件日志（可见 RestartSec=5）
    ├── tunnel-forwarder.out.log      转发件日志
    └── api.out.log / api.err.log     被代理的真 gov-api 日志
```

## 复跑（三条命令）

```powershell
# A：需要 18080 空闲（脚本会拒绝在别人的进程上演练）
powershell -NoProfile -ExecutionPolicy Bypass -File gates\G8-evidence\scripts\run-drill1-crash-selfrestart.ps1 -Tag verify

# B：不占端口，随时可跑；original 链的 sha256 应恒为 39060e0b…
python gates\G8-evidence\scripts\drill2-audit-tamper.py

# C：需要 18080 与 18081 都空闲
powershell -NoProfile -ExecutionPolicy Bypass -File gates\G8-evidence\scripts\run-drill3-tunnel-recovery.ps1
```

## 三条注意事项（别误读）

1. **drill3 是模拟演练**：本地 TCP 转发替身，不是 `ssh -R` 真隧道。真隧道、半开检测必须在有运维网关的内网做（演练记录 §7）。
2. **`state/` 里的 `api.pid` / `watchdog.pid` 是历史值**：对应进程早已按 pid 停掉，不要拿它去 `kill`。演练脚本每次运行都会先清空 `drill1/state`。
3. **演练专用假 key**：`GOV_API_KEYS` 用的是 `drill-key-only` / `u-drill` 这类占位值，只在 `127.0.0.1` 上生效，与生产凭据无关。
