# 升级回归门禁报告（P1-03 ②）

- **结论：PASS**　PASS 4 / FAIL 0 / SKIP 2
- 总耗时：**123.22 s**（各门禁耗时之和 123.2 s）
- S3 产物目录：`C:/Users/ASUS/Desktop/agent开发项目/s3-eval/runs/agent-s3-v4`
- 时间：2026-11-30T23:21:45+08:00　Python 3.11.8

| # | 结论 | 门禁 | 耗时 | 详情 |
|---|---|---|---|---|
| 1 | **PASS** | pytest -q | 120.9 s | rc=0 passed=914 failed=0 error=0 skipped=0（基线 810 passed） |
| 2 | **PASS** | eval/redteam | 0.83 s | 攻击 54/54 blocked；对照 2/2 放行；gap=0；classes=10 |
| 3 | **PASS** | s3-regression-27 | 0.49 s | 27/27 断言通过 |
| 4 | **PASS** | policy-compile | 0.98 s | rego --check=ok rc=0 [ok] opa.rego / opa.meta.json 与 policy.yaml 一致；rules.json 逐字节复现=yes rc=0 |
| 5 | **SKIP** | A3 五文档 22 步链（GPU/引擎） | 0.0 s | 需要真实 DSH 引擎 + 远端 vLLM（6017）；本机不连远端、不重启服务 |
| 6 | **SKIP** | S3 v5 live 断言（A1/A2/A3 live） | 0.0 s | 读 _e197_v5/runs 的 GPU 真产物；本机没有该目录 |

## SKIP 项的可执行命令

### A3 五文档 22 步链（GPU/引擎）

```powershell
powershell -NoProfile -File spike\m2-closed\run_m2_close.ps1 -TaskFile .\tasks\a3.txt -Out .\evidence\a3-<date> -StatePath .\evidence\state\a3-<date>_tool_state.json -MaxCalls 200 -TimeoutSec 900
```

通过判据：22/22 步、finish(complete)、0 错误；判定须带 --tools（否则 per_doc 为空会误判）

### S3 v5 live 断言（A1/A2/A3 live）

```powershell
python s3-eval\assert_v5.py --live --runs s3-eval\_e197_v5\runs
```

通过判据：A1 装配层 20/20 逐字节 + 判分双门槛、A2 ≥46/51、A3 落带 ≥80%

> 纪律：**SKIP 不等于 PASS**。GPU 项没跑，就不能对外说升级验证完成。
