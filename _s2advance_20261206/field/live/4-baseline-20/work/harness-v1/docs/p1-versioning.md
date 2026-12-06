# 配置 / Prompt / 工具版本化（P1-01 / ②）

> 代码：`tools/version_registry.py` ｜ 登记表：`tools/versions.json`
> 测试：`tests/test_version_registry.py`

## 1. 为什么是“内容指纹”而不是人写版本号

策略、工具元数据、Prompt、profile 分散在多个目录；改一个换行、改一条 allowlist，
都会改变运行时裁决。人写 semver 容易忘、也容易撒谎。本方案：

- 每个受管文件算 **`sha256:` + 归一化（CRLF→LF）字节** 指纹；
- 登记表为每个组件维护 `version`（整数修订号）与 `changelog`（谁、何时、为什么变）；
- 升级门禁 `--check` 比对当前文件与登记表，有漂移即 FAIL；
- 改完文件后 `--bump --note "..."` 记录变更，**强制留下变更理由**。

归一化换行保证 Windows/Linux 同内容同指纹，避免“检出换行不同 → 假漂移”。

## 2. 受管组件（11 个）

| id | 文件 | 类型 |
|---|---|---|
| `policy.policy_yaml` | `policy/policy.yaml` | 策略规则（首匹配 + 默认拒绝） |
| `policy.tools_yaml` | `policy/tools.yaml` | 工具属性单一事实源 |
| `policy.rules_json` | `policy/policy.rules.json` | L1 插件读取的编译产物 |
| `prompt.S1` | `scenarios/prompts/S1-policy-qa.v0.md` | S1 Prompt |
| `prompt.S2` | `scenarios/prompts/S2-doc-draft.body.v0.md` | S2 正文 Prompt |
| `prompt.S2.full` | `scenarios/prompts/S2-doc-draft.v0.md` | S2 装配版 Prompt |
| `prompt.S3` | `scenarios/prompts/S3-minutes.v0.md` | S3 Prompt |
| `prompt.module` | `scenarios/prompting.py` | Prompt 版本号/组装逻辑 |
| `profile.dsh_template` | `dsh/profile/cordis.patch.yml` | profile 模板（单一来源） |
| `profile.dsh_home_biz` | `dsh/dsh-home/profiles/biz/cordis.patch.yml` | 部署后运行期 profile 快照 |
| `tool.adapter.gov_doc_stub` | `tools/adapters/gov_doc_stub.py` | 真实工具样板适配器 |

Prompt 组件的 `meta.prompt_version` 从 `scenarios/prompting.py` 的
`PROMPT_FILES/PROMPT_VERSIONS` **读取**，不复制常量；模板内容变了而版本号没改，
`prompt.S1` 的 `digest` 仍会漂移——这正是要抓的。

## 3. 登记表结构（`tools/versions.json`）

```json
{
  "schema_version": 1,
  "generated_at": "2026-11-30T15:12:00+00:00",
  "revision": 1,
  "changelog": [
    {"registry_revision": 1, "recorded_at": "...", "note": "P1-01 initial registration",
     "added": ["policy.policy_yaml", "..."], "changed": []}
  ],
  "components": {
    "policy.policy_yaml": {
      "id": "policy.policy_yaml",
      "kind": "policy",
      "path": "policy/policy.yaml",
      "version": "1",
      "digest": "sha256:7609fb57...",
      "exists": true,
      "meta": {},
      "changelog": [
        {"version": "1", "digest": "sha256:7609fb57...",
         "recorded_at": "...", "note": "P1-01 initial registration"}
      ]
    }
  }
}
```

- `version`：组件级修订号，digest 变化才 +1；
- `changelog`：每组件独立；顶层 changelog 记录每次 bump 的 `added/changed` 汇总；
- 组件消失时保留历史并标 `exists=false`（不静默删除）。

## 4. 用法

```powershell
cd harness-v1
$env:PYTHONPATH="src"

# 漂移检测（默认动作）；有漂移 exit 1
python tools/version_registry.py --check

# 记录变更；改完 policy/prompt/profile 后必须跑
python tools/version_registry.py --bump --note "tighten egress allowlist"

# 机器可读
python tools/version_registry.py --check --json
```

输出示例（当前基线）：

```text
[versions] registry revision=1 components=11
  OK      policy.policy_yaml                 v1   policy/policy.yaml sha256:7609fb57b27b
  OK      policy.rules_json                  v1   policy/policy.rules.json sha256:d7c2022b5b88
  ...
[versions] PASS: no drift
```

## 5. 与升级门禁的关系

`tools/regression_gate.py` 目前把 **parity（编译期一致性）** 作为硬门禁；
`version_registry --check` 是同一思路的“人类可读版本账本”，建议在发布流程中
与 gate 串联：

```powershell
python tools/version_registry.py --check; if ($LASTEXITCODE -ne 0) { throw "config drift" }
python tools/regression_gate.py
```

> 未把 `--check` 塞进 pytest：它会依赖仓库内所有受管文件，一旦改 Prompt 就红，
> 不适合作为单测；它是**发布门禁**，由 CI/发布脚本调用。

## 6. 限制

- 只登记“内容”，不登记语义 diff/审批人；变更理由靠 `--note`；
- `policy.rules.json` 是编译产物：若只改 `policy.yaml` 忘了重新编译，
  `version_registry` 能看到两个组件同时漂移，`regression_gate` 的 parity 会直接 FAIL；
- profile 只登记模板与部署副本，不登记 `node_modules` 里的插件实现（插件版本由
  `dsh/setup_home.py` 的复制摘要与 E2E 负责）。
