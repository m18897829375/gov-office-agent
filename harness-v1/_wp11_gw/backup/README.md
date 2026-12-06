# 备份与“既有文件改动”声明（P1-01）

## 1. 结论

P1-01 的改动分两类：

1. **新增文件**（主体）：
   `tools/**`、`docs/p1-*.md`、`tests/test_gov_doc_stub.py`、
   `tests/test_version_registry.py`、`tests/test_regression_gate.py`、`P1-01-REPORT.md`；
2. **既有文件只改了 1 处快照常量**（按 lead 收口指令）：
   `tests/test_scenario_pipeline.py` 的 `boundary.src.digest` 黄金值
   `sha256:7358865b → sha256:b0972850`。

改前备份：`_wp11_gw/backup/tests/test_scenario_pipeline.py.bak`；
diff：`_wp11_gw/existing-file-diff.patch`（old→new，仅快照常量 + 归因注释，
**未改任何行为断言/评分口径**）。

其余既有文件（`src/core、policy、scenarios、mcp、plugins、dsh/profile、conftest`）
P1-01 **未改**。

## 2. 为什么快照常量会变（归因 P1-02，不是 P1-01）

`_wp11_gw/external-changes.json` 记录：`src/gov_harness/gateway.py`（23:05:50）、
`api/app.py`（23:05:59）、`api/auth.py`（23:05:34）在 P1-01 期间被**并发工作流 P1-02**
修改。当前 `gateway.py` 与 `deploy/bundle/tree/.../gateway.py`（旧拷贝）的唯一 diff 是
P1-02 注释的身份注入审计字段：

```diff
decision.made / deny 审计追加：
+ tenant_id=ctx.subject.tenant_id,
+ args_digest=args_digest,
+ subject=ctx.subject.to_dict(),
```

`boundary.src.digest` 覆盖 `src/` 下 14 个文件，因此从 `7358865b` 变为
`b0972850…`。**P1-01 没有改 gateway.py**；不能回退 gateway.py（会撤销 P1-02 的
已评审改动），故按 lead 第 2 条只更新快照常量并注明 old→new。

## 3. 目录内容

```text
_wp11_gw/backup/
  README.md
  manifest.json          # 15 个采集时点文件的 sha256 + 字节数 + 采集时间
  baseline/              # 与仓库相对路径一致的只读副本（采集时点 = 23:09 之后）
  tests/test_scenario_pipeline.py.bak   # 改前原文（P1-01 唯一改动的既有文件）
_wp11_gw/existing-file-diff.patch       # 上面那处改动的 old→new diff
_wp11_gw/changes.diff                   # 全部新增文件的 /dev/null diff
```

> 本仓不是 git 仓，且 P1 期间多个 builder 并发写同一棵树；快照只代表采集时状态，
> 不是整棵树的“改前基线”。P1-01 的测试基线证据是
> `_wp11_gw/raw/pytest-baseline-before.txt`（23:02，810 passed）。

## 4. 复核

```powershell
cd harness-v1
powershell -File _wp11_gw/scripts/backup_baseline.ps1   # 重新采集（会覆盖 baseline/）
python _wp11_gw/scripts/make_diff.py                    # 重新生成新增文件 diff
```

## 5. 受管配置的“版本备份”另有一套

配置/Prompt/profile 的内容指纹与 changelog 在 `tools/versions.json`（见
`docs/p1-versioning.md`）；那是**逻辑版本账本**，不是文件备份。
