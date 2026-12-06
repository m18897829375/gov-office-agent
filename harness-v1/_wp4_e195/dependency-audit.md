# 外部依赖清零审计（WP4-3）

> 审计对象：**离线包内会被装载的运行时树** `harness-v1/deploy/bundle/tree/harness-v1`
> （= 目标机 `/root/gov/app/harness-v1`，195 个代码/配置/文档文件）。
> 审计器：[`audit_external_endpoints.py`](./audit_external_endpoints.py)（可复跑，退出码 0 = 运行时外部端点 0 个）。
> 机读结果：[`evidence/external-endpoint-scan.json`](./evidence/external-endpoint-scan.json)。
> 时间：2026-11-30，目标机 `autodl-container-d56wh1f4uf-e57835c5`（Ubuntu 20.04 / x86_64）。

## 0. 结论（先行）

| 项 | 结论 | 证据 |
|---|---|---|
| 运行时外部 HTTP(S) 端点 | **0 个** | 审计器 `runtime_external_count = 0`，exit 0 |
| 运行时出站调用点 | 4 处，**全部回环**（127.0.0.1） | 见 §2 表 |
| judge 是否属运行时 | **否**，只在 `eval/`，且 `HttpJudge` **默认不启用** | `eval/judge.py:8` 注释 + `--judge-url` 入参 |
| judge 打哪里 | 本机 vLLM（`127.0.0.1:6017/v1`，模型 `moe-a3b`） | `eval/run_latency_eval.py:163` |
| DeepSeek 官方 API 依赖 | **0 处**：全树无 `DEEPSEEK_API_KEY` / `OPENAI_API_KEY` / `api.deepseek.com` / `sk-…` 字面量 | 审计器 `key_pattern_hits` 里只有 23 条 `GOV_API_KEYS`（**入站**鉴权） |
| 断网可运行性 | 在 syscall 级断网下安装成功 + 服务启动 + `/v1/healthz` 200 | `evidence/04-install-offline.log`、`07-serve-health.log` |
| evalbench venv | 目标机**不存在**（`/root/autodl-tmp/venvs` 目录都没有） | 见 §5 |

一句话：**控制面运行时是"零外部 API"的**——它只跟本机回环上的三个东西说话：自己的
SQLite/文件、可选的 OPA sidecar（127.0.0.1:8181，默认走 builtin 不启用）、以及（部署方
显式配置的）本机模型引擎（127.0.0.1:6017）。模型权重与推理引擎不在本包内，也不由本包拉起。

## 1. 审计方法（可复跑）

```powershell
# 本地：扫包内运行时树
python harness-v1\_wp4_e195\audit_external_endpoints.py `
  --tree harness-v1\deploy\bundle\tree\harness-v1 `
  --json harness-v1\_wp4_e195\evidence\external-endpoint-scan.json
# 期望：runtime 外部端点 = 0，exit 0

# 远端（装完之后扫真实安装树，同样应为 0）
/root/gov/venv/bin/python /root/gov-deploy/wp4/audit_external_endpoints.py --tree /root/gov/app/harness-v1
```

口径：
- 只扫**运行时会加载**的目录（`src api context obs training policy authz sandbox supply scripts plugins deploy`）；
- 排除 `test/ tests/ *.test.js test_*.py`、`node_modules/`、`__pycache__/`；
- 回环（`127.0.0.0/8`、`localhost`、`::1`、`0.0.0.0`）与 XML/Schema 命名空间不算端点；
- `*.md` 里的 URL 单独归类为"文档提及"，不算端点。

## 2. 运行时出站调用点清单（4 处，全部回环）

| # | 位置 | 目标 | 方向 | 触发条件 | 处置 |
|---|---|---|---|---|---|
| 1 | `src/gov_harness/policy_opa.py:33` `DEFAULT_URL="http://127.0.0.1:8181"` | 本机 OPA sidecar | 回环 | **仅** `GOV_PDP=opa` 时；默认 `builtin` | 保留。可选件，`deploy/systemd/gov-opa.service` 默认不 enable |
| 2 | `scripts/web_server.py:69,91` | 本机引擎 `127.0.0.1:6017` | 回环 | 运维台页面探活 | 保留。只读探活，`--base-url` 可覆盖 |
| 3 | `plugins/gov-approval/lib/index.js:116,135,173` `fetch(base…)` | `channel.url`（本服务自身/内网 base） | 内网 | 审批面板拉 `deferred` 列表 | 保留。base 来自宿主 channel，不是硬编码域名 |
| 4 | `sandbox/egress_proxy.py:452` `socket.create_connection` | 工具侧出网（唯一真实出站口） | 外部 | **默认 deny**：域名 allowlist 未命中即拒；解析后必须是公网 IP；云元数据地址**永远**拒绝 | 保留。这是"受控出网"闸门本身，不是依赖；`GOV_EGRESS_ALLOWLIST` 为空时等于全拒 |

补充：`sandbox/target-host-checklist.md:72` 提到 `169.254.169.254`，是**检查项**（要求阻断
云元数据服务），不是代码调用点。

## 3. judge 只属评测设施的证据

| 证据 | 内容 |
|---|---|
| 位置 | `eval/judge.py`、`eval/run_latency_eval.py`、`agent-eval-v1/run_eval.py` —— 都在 `eval/`/独立评测包里，`api/`、`src/gov_harness/` 不 import 它们 |
| 默认关闭 | `eval/judge.py:8`："`HttpJudge`：OpenAI 兼容端点（默认**不启用**，需显式传 `--judge-url`）" |
| 默认指向 | `eval/run_latency_eval.py:163`：`--base-url` 默认 `http://127.0.0.1:6017/v1`（本机引擎） |
| 无外部 key | `eval/judge.py:99` `api_key: str = "EMPTY"`；`agent-eval-v1/run_eval.py:76` 同 |
| 服务启动路径 | `deploy/serve_api.py` → `gov_harness.cli.build_runtime` → `api.app.create_app`；**整条链不 import `eval`**（`verify_install.py` 的 imports 检查项也只查 `eval.gate`） |

即：评测（judge）是**评测设施**的行为，服务（控制面）跑起来不需要它。评测用的模型也是
本机引擎，不是外部 API。

## 4. DeepSeek API key 只走环境变量的核对

审计器对全树 195 个文件做 5 类模式扫描：

| 模式 | 命中 | 说明 |
|---|---|---|
| `DEEPSEEK_API_KEY` | **0** | 全树无引用 |
| `OPENAI_API_KEY` | **0** | 全树无引用 |
| `api.deepseek.com` | **0** | 无硬编码官方端点 |
| `"sk-…"` 字面量 | **0** | 无内联密钥 |
| `GOV_API_KEYS` | 23 | **入站**鉴权（本服务校验调用方），不是出站 key |

- 密钥的唯一入口是 `EnvironmentFile=/etc/gov/gov.env`（`GOV_API_KEYS`，见
  `deploy/gov.env.example`），文件权限要求 `0640 gov:gov`，禁止进版本库。
- 空值 = **fail-closed**：`serve_api.py:96-104` 直接 exit 2，不监听端口（本轮实测：
  带 key 启动 `supply gate PASS`；不带 key 时拒绝启动的行为由代码与 pytest 覆盖）。
- 模型侧 key：`MOE_A3B_API_KEY`（本机引擎占位 `EMPTY`/`local-vllm-none`），同样是环境变量，
  不是官方 API key。

## 5. evalbench venv 清理

| 检查 | 结果 |
|---|---|
| `/root/autodl-tmp/venvs` 是否存在 | **不存在**（`ls: cannot access '/root/autodl-tmp/venvs': No such file or directory`） |
| `/root/autodl-tmp/venvs/evalbench` | **本机不存在**（无 venv 目录，亦无残留） |

清理脚本（幂等；本机执行结果为 no-op，仍保留以便其它机器复核）：

```bash
# _wp4_e195/cleanup_evalbench.sh
VENV=/root/autodl-tmp/venvs/evalbench
if [ -d "$VENV" ]; then
  du -sh "$VENV"; python3 -c "import sys" 2>/dev/null
  rm -rf "$VENV"
  echo "removed $VENV at $(date -Iseconds)"
else
  echo "NOT PRESENT: $VENV ($(date -Iseconds))"
fi
```

用"删目录"而不是 `pip uninstall`：evalbench 是**独立 venv**，删目录即彻底移除，不会碰到
系统 site-packages，也不会误伤 `/root/gov/venv`（两者路径无交集）。

## 6. 残留风险与处置建议

| 风险 | 现状 | 建议 |
|---|---|---|
| `plugins/gov-approval` 的 `fetch(base)` 打到内网地址 | base 来自宿主 channel，非硬编码 | 生产用 `IPAddressAllow=localhost`（`systemd/gov-api.service` 已带）兜底 |
| OPA sidecar 若启用会开 8181 | 默认 `GOV_PDP=builtin`，单元默认不 enable | 启用需过 `scripts/parity_builtin_vs_opa.py` 一致性实验 |
| 模型引擎 `127.0.0.1:6017` 由外部（vLLM 线）提供 | 本包不拉起、不管理 | 引擎不在时 `/v1/healthz` 仍 200（`engine:"unknown"`），`/v1/models` 会显示 failover 状态；属预期 |
| 构建期才需要的外网（`hf-mirror.com`、`api.github.com`、`gh-proxy.com`） | 只在 `experiments/` 里，**不在包内** | 无需处置；包内不含 `experiments/` |
