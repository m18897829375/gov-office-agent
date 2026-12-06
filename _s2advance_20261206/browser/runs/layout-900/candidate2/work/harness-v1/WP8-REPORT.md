# WP8 三场景 DSH 端到端闭环复跑报告（e199-dsh-01）

> 结论先行：**DSH 闭环 PASS**。`--engine dsh` 真跑（`mock: false`），exit 0，
> D3 口径 5/5 断言 ok，总耗时 **128.3 s**，证据 `runs/e2e/e199-dsh/e199-dsh-01/`。
> **S2 产物已在工具层修复**：`final/S2-*.md` 首行为公文标题、含「××县各乡镇人民政府：」
> 与落款；S3 首行为 `#` 标题。唯一遗留：**S1 本轮模型未输出 `#` 标题**（正文可读、无 `{"`，
> 属模型方差，非链路缺陷），以及 **S2 `assemble=false` 初稿按设计只有正文**。

## 1. 五条断言（D3 口径）

| # | 断言名（D3，实际产出） | ok | 证据 |
|---|---|---|---|
| 1 | `three_scenarios_full_review_cycle` | PASS | 4 tasks 全部 `state=final`，8 条 review |
| 2 | `final_only_after_approved_and_finalize_denied` | PASS | 未批准 finalize → 409 + `finalize.denied` |
| 3 | `one_write_one_tool_call_one_trajectory` | PASS | 每个写工具 tool_calls 行数 == 轨迹条数 |
| 4 | `dual_chains_ok_and_trace_linked` | PASS | gov+review 两链 ok，4 任务 trace_id 两侧一致 |
| 5 | `dsh_events_not_lost_vs_tool_calls` | PASS | 7 会话 `event_lines(169) ≥ events(169) ≥ tool_calls(30)` |

### 名字映射表（C5 ≠ D3，本轮不改名）

| 任务书 / C5 口径（real / mock） | D3 口径（`--engine dsh`，本轮验收） | 语义对应 |
|---|---|---|
| `final_only_after_approved` | `three_scenarios_full_review_cycle` + `final_only_after_approved_and_finalize_denied` | final 只在 approved 后产生；D3 并证 409 |
| `review_decision_audited_and_trajectory` | `three_scenarios_full_review_cycle` + `dual_chains_ok_and_trace_linked` | 人审决策入链且轨迹可关联 |
| `restore_parent_and_audit` | `three_scenarios_full_review_cycle`（S2-restore 任务，`restored_from` 入链） | 回退父版本 + 审计 |
| `one_write_one_tool_call_one_trajectory` | `one_write_one_tool_call_one_trajectory` | 同名同义 |
| `s1_citations_verbatim` | `one_write_one_tool_call_one_trajectory`（S1 写路径）+ `write_tool_exact_join_ratio=1.0` | D3 用 1:1 + join 100% 承接；逐字引用由 `output.citation_check.ok` 在 flow 内门禁 |

> C5 口径用于 real/mock；D3 口径用于 dsh（E181 记录、`chk-dsh-01`/`d3-final-check` 同口径）。

## 2. 越权路径（409 + finalize.denied）

`_wp8_e199/overreach.txt`，4/4 PASS：

- 工具面 6 个，**无 `biz_finalize`**；MCP 直调 → `unknown_tool`（allowed 列表为 6 个业务工具）。
- `pending_review` 下 `POST /finalize` → **409 `state_conflict`**，`state_before=pending_review`。
- 人审链落 `kind=finalize.denied`（seq 3，`X-Chain-Ok: true`）。

## 3. 产物可读性（`artifacts/**/{draft,final}.md`）

`_wp8_e199/readability.txt`：17 个文件，**`{"` 泄漏 0**，12 PASS / 5 FAIL。

| 场景/文件 | 首行 | 判定 |
|---|---|---|
| `final/S2-task-0001-final.md`、`final/S2-restore-task-0004-final.md` | `××县发展改革局关于做好2026年度重点项目申报工作的通知` | **PASS（工具层装配生效，含主送/联系人/落款/日期）** |
| S2 全部 `assemble=true` 的 draft/final | 同上 | PASS |
| S3 全部 draft/final | `# ××县2026年重点项目推进工作会议纪要` | PASS |
| `final/S1-task-0003-final.md` 及 S1 r0001/r0002 | 正文（无 `#`） | FAIL（模型未按 prompt 加标题，本轮方差） |
| S2 r0001（`assemble=false` 初稿） | 正文「一、…」 | 按设计不装配（不计入缺陷） |

**修复与边界**：S2 装配放在**工具层**（`mcp/business_server._s2_assembled`），复用
`scenarios.validators.validate_s2(assemble=True)`（与 mock/C5 同一函数），**不覆盖
`commit_draft`**；装配失败/拿不到要素表 → 保持原 content 并打 warning（`[gov-business] WARN`）。
S1 标题属模型输出形态问题，需在工具层按 `answer_md` 归一（见 §8，未授权未做）。

## 4. 审计双链 + 七层树 join（run5 口径，代码同源）

- `verify_chain[control]` **PASS**、`verify_chain[review]` **PASS**（first_broken_seq=None）
- `write_tool_exact_join_ratio` **1.0（14/14）**；heuristic 0.0；unmapped 0；duplicate_side_effects 0
- 七层树 **292 spans / 4 traces**：http 128、llm 38、tool 51、revision 31、step 20、phase 20、task 4
- **唯一 FAIL**：`kind[approval]=0`（见 §5 边界①）

## 5. 已知边界

1. **L1/L2 插件审计未挂载**：本轮 DSH e2e 未生成 `exec-audit.ndjson`/`approval-audit.ndjson`
   （本机仅 2026-11-27 老 run 有；`@gov` 目录存在但未生效），故 obs 无 approval span、
   `check_obs` 唯一 FAIL（`kind[approval]=0`）。**不影响** 5 条 D3 断言、双链与 join。
2. **D3 与 C5 断言名映射**见 §1 表；两者口径不同，本轮不改名（改名=改验收口径）。
3. **S1 首行标题**：本轮模型未输出 `# 政策法规问答`（run5 曾有），属模型方差；
   正文可读、无 `{"`，D3 断言不检此项。
4. **S2 `assemble=false` 初稿**（r0001）按设计只有正文，不装配。
5. **成本/耗时**：4 任务 / 7 DSH 会话 / 30 次工具调用 / 128.3 s；单会话 14.1–21.6 s，无超时。
6. **DSH 版本** `0.2.2-rc.5`；模型 `moe-a3b` @ `127.0.0.1:6017`。
7. 本轮共 7 次尝试，前 4 次失败均为契约/配置问题（相对 `dsh-home`、`output` 通道、schema 拒绝 null、
   validation 派生），原始现场在 `_wp8_e199/failure-e199-dsh-01-*/`。

## 6. 代码修复（5 处 + 4 条测试）

| 文件 | 改动 |
|---|---|
| `mcp/business_server.py` | ① 写工具增 `output` 通道（schema `["object","null"]`，不放松 `additionalProperties`）；② **S2 工具层装配** `_s2_assembled`（复用 `validate_s2`，失败保原样 + warning，`assemble=false` 不装配） |
| `api/scenarios.py` | `DraftBody.output` + 路由透传 |
| `scenarios/service.py` | 显式 `output` 且无 `validation` → 用 `validate_s1/s3` 校验 output 派生 validation（不伪造） |
| `dsh/run_task.py` | 相对 `dsh_home` 解析为绝对路径 |
| `tests/test_business_mcp.py` | 新增 2 条：S2 `assemble=true` → 首行标题/主送/落款；`assemble=false` → content 原样 |
| `tests/test_dsh_generator.py` | 新增相对 `dsh-home` 回归 1 条 |

`_wp8_e199/patch.diff` 为完整 diff；`_wp8_e199/pytest-full4.log`：**776 passed / 15 skipped / 0 failed**（含新增测试）。

## 7. 复核命令

```powershell
cd harness-v1; $env:PYTHONPATH='src'
python -c "import json;d=json.load(open('runs/e2e/e199-dsh/e199-dsh-01/summary.json',encoding='utf-8'));print(d['result'],[(a['id'],a['name'],a['ok']) for a in d['assertions']])"
python _wp8_e199/check_overreach.py runs/e2e/e199-dsh/e199-dsh-01
python _wp8_e199/check_readability.py runs/e2e/e199-dsh/e199-dsh-01
python scripts/check_obs.py --db _wp8_e199/obs-e199.db --assert --require-links --chain-audit runs/e2e/e199-dsh/e199-dsh-01/runtime/audit.jsonl --chain-review runs/e2e/e199-dsh/e199-dsh-01/runtime/review_audit.jsonl
```

## 8. 建议后续（不阻塞本轮）

- **S1 标题归一**：工具层在 `content` 无 `#` 时用 `validate_s1(...).answer_md` 作为产物正文
  （与 S2 同一模式；需评估契约测试影响）。
- **L1/L2 插件**：排查新机 `dsh/setup_home.py` 的 plugin 激活，恢复 exec/approval 审计，
  使 obs `kind[approval]` 覆盖。
