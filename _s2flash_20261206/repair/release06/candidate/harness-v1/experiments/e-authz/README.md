# 对比实验 E：授权引擎四臂对照

一键复现：

```powershell
cd harness-v1\experiments\e-authz
$env:PYTHONPATH = "$PWD\env\site"            # Casbin 装在这里（隔离，不进全局）

python cases.py                               # 生成 80 条用例（期望值独立推导）
python run_all.py --arms builtin,casbin --rounds 3 --n 2000

# 需要 sidecar 的两臂（二进制缺失时会记 unavailable，不会造假数据）
python services.py start opa                  # 127.0.0.1:8181
python run_all.py --arms opa --rounds 3 --n 2000
python services.py start openfga              # 127.0.0.1:8080
python run_all.py --arms openfga --rounds 3 --n 2000
python services.py stop
```

产物：`results/results.json`（中位数 + 逐轮原始值 + 覆盖率 + 错误用例）、`results/run-*.json`（每次跑批快照）、`env/`（版本、二进制 sha256、指纹）。

说明：
- **本轮只实测了 A（内置）与 C（Casbin）**；B（OPA）/D（OpenFGA）因本机对 GitHub 大文件传输被限速到不可用（90 s 仅 0.63%），未能取到二进制，结果记 `unavailable`，详见 `report.md` §2。到有 GitHub 出口的机器上跑上面两条 sidecar 命令即可补齐，代码与判据都已就绪。
- `egress` 是网关层前置检查，四臂共用 `arms/common.py::egress_denial()`，只比较 PDP 本身；
- Casbin/OpenFGA 无法原生表达 `require_approval` 与规则名，由适配层映射——这正是"映射成本"指标的来源；
- 本机 `github.com` 超时，二进制经 `api.github.com` release asset 接口取（`fetch_binaries.py`，受 60 次/小时配额）。
