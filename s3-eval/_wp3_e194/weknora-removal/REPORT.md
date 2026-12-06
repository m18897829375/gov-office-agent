# WeKnora 插件删除：前后 diff + 验证

- 生成：2026-11-30T18:08:31+0800　｜　dry_run=False
- 插件：`@wxg-prc-cpg/dsh-weknora`（DSH 知识库插件，配置指向 `http://localhost:8090/api/v1`）
- 处理范围：`~/.dsh/profiles/{desktop,web}` 的 `cordis.patch.yml`（覆盖块）与 `package.json`（dependencies + `dsh.profile.bundles`）

## 1. diff（删除项）

```diff

--- a/profiles/desktop/cordis.patch.yml
+++ b/profiles/desktop/cordis.patch.yml
@@ -26,16 +26,4 @@
     completion: api-key
 
-# WeKnora knowledge-base plugin (@wxg-prc-cpg/dsh-weknora), pointed at the
-# local Docker deployment (APP_PORT=8090). The bundle layer's env-driven
-# row is overridden by this literal config after each boot.
-# NOTE: use override (no `insert:`), not insert — the plugin's own
-# cordis.patch.yml already inserts the `weknora` row as a bundle layer;
-# inserting it again causes "duplicate loader entry id" at boot.
-- id: weknora
-  name: "@wxg-prc-cpg/dsh-weknora"
-  config:
-    baseUrl: http://localhost:8090/api/v1
-    apiKey: <redacted>
-    knowledgeBaseIds: []
 - id: subagent-model-selection-settings
   name: "@deepseek-ai/dsh-tool-subagent/model-selection-settings"
--- a/profiles/desktop/package.json
+++ b/profiles/desktop/package.json
@@ -5,5 +5,4 @@
     "@nanmicoder/dsh-agent-teams": "^0.1.23",
     "@smalltailqwq/dsh-client-ui-skin-maid-atelier": "link:C:/Users/ASUS/Desktop/dsh-deep-whale/maid-atelier",
-    "@wxg-prc-cpg/dsh-weknora": "^0.1.0",
     "dsh-cache-keepalive": "^0.6.1",
     "dsh-computer-use-win": "0.5.2",
@@ -22,5 +21,4 @@
         "@deepseek-ai/dsh-base",
         "@deepseek-ai/dsh-web-app",
-        "@wxg-prc-cpg/dsh-weknora",
         "dshmarket",
         "@nanmicoder/dsh-agent-teams",
--- a/profiles/web/cordis.patch.yml
+++ b/profiles/web/cordis.patch.yml
@@ -2,15 +2,3 @@
 # a top-level YAML array of loader patch entries (id-targeted config
 # overrides, disables, and insert lists; `!!js` expressions allowed).
-
-# WeKnora knowledge-base plugin (@wxg-prc-cpg/dsh-weknora), pointed at the
-# local Docker deployment (APP_PORT=8090). The bundle layer's env-driven
-# row is overridden by this literal config after each boot.
-# NOTE: use override (no `insert:`), not insert — the plugin's own
-# cordis.patch.yml already inserts the `weknora` row as a bundle layer;
-# inserting it again causes "duplicate loader entry id" at boot.
-- id: weknora
-  name: "@wxg-prc-cpg/dsh-weknora"
-  config:
-    baseUrl: http://localhost:8090/api/v1
-    apiKey: <redacted>
-    knowledgeBaseIds: []
+[]
--- a/profiles/web/package.json
+++ b/profiles/web/package.json
@@ -5,5 +5,4 @@
     "@dsh-external/dsh-client-ui-skin-maid-atelier": "link:C:/Users/ASUS/Desktop/dsh-deep-whale/maid-atelier",
     "@nanmicoder/dsh-agent-teams": "^0.1.13",
-    "@wxg-prc-cpg/dsh-weknora": "^0.1.0",
     "dsh-ecommerce": "link:C:/Users/ASUS/Desktop/workspace/dsh-ecommerce",
     "dsh-find-plugin": "^0.3.7",
@@ -18,5 +17,4 @@
         "@deepseek-ai/dsh-web-app",
         "@dsh-external/dsh-client-ui-skin-maid-atelier",
-        "@wxg-prc-cpg/dsh-weknora",
         "dshmarket",
         "@nanmicoder/dsh-agent-teams",
```

## 2. 删除后静态验证（每个 profile）

| profile | 时点 | YAML 可解析 | 条目数 | JSON 可解析 | weknora 残留引用 | patch 指向的包解析不到 | bundles 数 | bundles 解析缺失 |
|---|---|---|---|---|---|---|---|---|
| desktop | 删除前 | True | 9 | True | 6 | 3 | 15 | 0 |
| desktop | **删除后** | True | 8 | True | 0 | 3 | 14 | 0 |
| web | 删除前 | True | 1 | True | 6 | 0 | 10 | 0 |
| web | **删除后** | True | 0 | True | 0 | 0 | 9 | 0 |

> `patch 指向的包解析不到` 一列删除前后**都是同样的 3 个**（`@deepseek-ai/dsh-client-ui-chat`, `@deepseek-ai/dsh-client-ui-settings-account`, `@deepseek-ai/dsh-llm-deepseek-api-key`）：这些是本机profile 的 `node_modules` 里本来就没装的包（DSH 自带 bundle 由应用侧 asar 提供），与本次删除无关；删除**没有引入新的解析失败**，`bundles` 缺失为 0。

残留引用明细（应为空）：

```

残留引用明细（应为空）：

```
[desktop] 无
[web] 无
```

> 说明：`node_modules/@wxg-prc-cpg/dsh-weknora` 的包目录仍在（pnpm 装的依赖，未被 prune）。它已不在 `dsh.profile.bundles` 里，**不会被 loader 载入**；要彻底清盘可执行 `pnpm install`（本会话未跑，避免影响其它插件）。

## 3. 回滚

```powershell
# 逐个 profile 覆盖回备份（备份在 _wp3_e194/weknora-removal/before/<profile>/）
$b='C:\Users\ASUS\Desktop\agent开发项目\s3-eval\_wp3_e194\weknora-removal\before'
Copy-Item "$b\desktop\cordis.patch.yml" "$env:USERPROFILE\.dsh\profiles\desktop\cordis.patch.yml" -Force
Copy-Item "$b\desktop\package.json"     "$env:USERPROFILE\.dsh\profiles\desktop\package.json" -Force
Copy-Item "$b\web\cordis.patch.yml"     "$env:USERPROFILE\.dsh\profiles\web\cordis.patch.yml" -Force
Copy-Item "$b\web\package.json"         "$env:USERPROFILE\.dsh\profiles\web\package.json" -Force
# 或直接反向应用 diff：
git apply -R _wp3_e194/weknora-removal/diff.patch   # 仅当在该目录外有 git 管理时
```

回滚后需重启 DSH 才会重新加载插件。
