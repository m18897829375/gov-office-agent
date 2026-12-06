# WP13-B2A 证据（DSH 业务 profile → office 岗位）

本目录是 **B2A** 一次跑的现场证据，不含结论性数字以外的推断。均可用命令复算。

| 证据 | 文件 | 复算方式 |
|---|---|---|
| 全量回归 | `b2a-pytest.log`、`b2a-pytest-elapsed.txt` | `python -m pytest tests -q` → **983 passed / 0 failed / 0 skipped**，118.57 s（B1 基线 965 + 本段新增 18） |
| office home 自检 | `b2a-setup-home-check.json` | `python dsh\setup_home.py --check --json` → `ok=true`，模板与 home 副本 sha256 相同，skills 3 个 |
| 三场景 e2e | `b2a-e2e-01.log`、`../../runs/e2e/b2a-20261201/b2a-e2e-01/summary.json` | `python scenarios\e2e\run_e2e.py --engine dsh --run-id b2a-e2e-01 --out runs\e2e\b2a-20261201` → **6/6**、`engine=dsh`、`mock=false`、158.27 s、7 会话、32 次工具调用 |
| e2e 会话上下文 | `b2a-e2e-context.json` | 从 `b2a-e2e-01/dsh/*/session.v4.jsonl` 抽：7/7 会话都有 `Instructions from: AGENTS.md`、`<available_skills>`（4 条）、`request/header.tools` 11 个 |
| 冒烟会话（技能加载） | `../../runs/e2e/b2a-20261201/b2a-smoke-04/context-evidence.json` | `python _wp13_b2a\b2a_smoke_context.py --run-dir runs\e2e\b2a-20261201\b2a-smoke-04` → 退出 0、模型第一步 `skill → s2-doc-draft`（`status=completed`），并复述 AGENTS.md §1 与技能第一条铁律；`b2a-smoke-04/exec-audit.ndjson` 里这一行是 `skill | allow | allow-office-native-skill` |
| 冒烟驱动脚本 | `b2a_smoke_context.py` | 同上（含 L1/L2 与业务 MCP env 的同口径构造；`--run-dir` 会解析成绝对路径——DSH 子进程 cwd 是仓库父目录，相对路径会让审计写到外面） |

## 关键判定（都能在文件里逐条看到）

- **业务契约进上下文**：`Instructions from: AGENTS.md`（项目根）出现在 7 个 e2e 会话 + 冒烟会话；
  用户全局链是隔离 home 的 `$DSH_HOME/AGENTS.md`（不存在，所以没有宿主约定漏进来）。
- **技能进上下文**：`<available_skills>` 列到 `s1-policy-qa` / `s2-doc-draft` / `s3-minutes`；
  另有宿主程序化注册的 `diagnose-windows-sandbox-acl`（不是 `customSkillDirs` 的根，
  挡不住也不授能力，见 `dsh/README.md` §9）。
- **工具面**（`request/header.tools`，11 个）：`ask_user_question`、
  `list_mcp_resources`、`list_mcp_resource_templates`、`read_mcp_resource`、`skill`，
  加 6 个 `mcp__business__biz_*`。没有 fs/bash/pwsh/web/subagent/goal/plan/workflow。
- **真实业务会话里模型未加载技能**：e2e 的 32 次工具调用中没有 `skill` 调用——
  因为任务书（`scenarios/dsh_generator.py::_CONTRACT_HEAD/_INITIAL_STEPS`）把工具顺序写死了，
  并声明"禁止调用 6 个之外的任何工具"。**这是 B2B 要删步骤脚本的直接证据**：
  脚本在，技能就只是背景知识；脚本删掉，技能 + `allowed_tools` 才接管编排。
- **L1 白名单**：冒烟会话的 `b2a-smoke-04/exec-audit.ndjson` 里 `skill` 走
  `allow-office-native-skill`（不是默认 deny）；e2e 的 `exec-audit.ndjson` 里 6 个业务工具
  分别走 `allow-*-mcp` 规则。写工具仍然只有 3 个业务写工具，`defaults.deny` 未改。

## 不在本段范围

- 未改 `scenarios/**`（`_INITIAL_STEPS/_REVISE_STEPS` 归 B2B）、`deploy/**`、`api/**`、`src/**`；
- 未开 `tool-office`（理由见 `dsh/profile/cordis.patch.yml` §3.5）；
- `mcp/README.md` 未改（B2A 文档范围只到 `dsh/README.md`，`contract`/`allowed_tools` 的
  MCP 侧说明留给 B2B 一并补）。
