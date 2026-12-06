# 恢复演练报告（P1-03 ①）

- **结论：PASS**　失败 0 项 / SKIP 1 项
- 备份：`bk-20261130T231258-daily-drill`　来源 `C:/Users/ASUS/Desktop/agent开发项目/harness-v1/_wp11_ops/backups/bk-20261130T231258-daily-drill`
- 恢复目标：`C:/Users/ASUS/Desktop/agent开发项目/harness-v1/_wp11_ops/drill/restore-20261130T231301`（恢复前删除：False）
- **RTO（拷贝+建库，不含断言）：0.155 s**　断言耗时 0.762 s　合计 0.954 s
- 恢复文件：51/52
- 审计链：verify_chain[control]=PASS / verify_chain[review]=PASS

## 逐表行数（恢复 vs manifest）

| DB（源相对路径） | 表 | 恢复 | manifest |
|---|---|---|---|
| `obs/obs.db` | `obs_events` | 0 | 0 |
| `obs/obs.db` | `obs_links` | 0 | 0 |
| `obs/obs.db` | `obs_metrics` | 0 | 0 |
| `obs/obs.db` | `obs_spans` | 245 | 245 |
| `obs/obs-dsh.db` | `obs_events` | 0 | 0 |
| `obs/obs-dsh.db` | `obs_links` | 80 | 80 |
| `obs/obs-dsh.db` | `obs_metrics` | 0 | 0 |
| `obs/obs-dsh.db` | `obs_spans` | 1462 | 1462 |
| `runs/web-v1/state.db` | `approvals` | 0 | 0 |
| `runs/web-v1/state.db` | `audit_index` | 40 | 40 |
| `runs/web-v1/state.db` | `dead_letters` | 0 | 0 |
| `runs/web-v1/state.db` | `id_sequence` | 7 | 7 |
| `runs/web-v1/state.db` | `idempotency` | 18 | 18 |
| `runs/web-v1/state.db` | `journal` | 36 | 36 |
| `runs/web-v1/state.db` | `steps` | 0 | 0 |
| `runs/web-v1/state.db` | `tasks` | 3 | 3 |
| `runs/web-v1/state.db` | `tool_calls` | 20 | 20 |
| `runs/web-v1/review.db` | `review_tasks` | 3 | 3 |
| `runs/web-v1/review.db` | `reviews` | 5 | 5 |
| `runs/web-v1/review.db` | `revisions` | 15 | 15 |
| `runs/web-v1/api.db` | `api_idempotency` | 3 | 3 |
| `runs/web-v1/api.db` | `api_pending` | 0 | 0 |
| `runs/web-v1/api.db` | `api_tasks` | 3 | 3 |
| `controlplane/state/state.db` | `approvals` | 0 | 0 |
| `controlplane/state/state.db` | `audit_index` | 0 | 0 |
| `controlplane/state/state.db` | `dead_letters` | 0 | 0 |
| `controlplane/state/state.db` | `id_sequence` | 4 | 4 |
| `controlplane/state/state.db` | `idempotency` | 0 | 0 |
| `controlplane/state/state.db` | `journal` | 0 | 0 |
| `controlplane/state/state.db` | `steps` | 0 | 0 |
| `controlplane/state/state.db` | `tasks` | 1 | 1 |
| `controlplane/state/state.db` | `tool_calls` | 0 | 0 |

## 断言明细

| 结论 | 断言 | 实际 | 期望 | 证据 |
|---|---|---|---|---|
| SKIP | `inventory[C:/Users/ASUS/Desktop/agent开发项目/s3-eval/_wp10_index/index]` | fingerprint-only | 非文件备份 | 索引说明只登记指纹，无实体可恢复 |
| PASS | `sha256[obs/obs.db]` | a8d4e5ab55399d03 | a8d4e5ab55399d03 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\db\obs… |
| PASS | `quick_check[obs/obs.db]` | ok | ok | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\db\obs… |
| PASS | `rows[obs/obs.db]` | 245 | 245 | tables=4 diff=— |
| PASS | `tables[obs/obs.db]` | ["obs_events", "obs_links", "obs_metrics", "obs_spans"] | ["obs_events", "obs_links", "obs_metrics", "obs_spans"] | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\db\obs… |
| PASS | `sha256[obs/obs-dsh.db]` | 2410b83ae2a0b761 | 2410b83ae2a0b761 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\db\obs… |
| PASS | `quick_check[obs/obs-dsh.db]` | ok | ok | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\db\obs… |
| PASS | `rows[obs/obs-dsh.db]` | 1542 | 1542 | tables=4 diff=— |
| PASS | `tables[obs/obs-dsh.db]` | ["obs_events", "obs_links", "obs_metrics", "obs_spans"] | ["obs_events", "obs_links", "obs_metrics", "obs_spans"] | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\db\obs… |
| PASS | `sha256[runs/web-v1/audit.jsonl]` | 3692392a60317e2e | 3692392a60317e2e | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\chain\… |
| PASS | `sha256[runs/web-v1/review_audit.jsonl]` | 9eed8f9c4262bbe4 | 9eed8f9c4262bbe4 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\chain\… |
| PASS | `sha256[runs/web-v1/journal.ndjson]` | 8bd74da32724bf5f | 8bd74da32724bf5f | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\chain\… |
| PASS | `sha256[runs/web-v1/state.db]` | b6f966f9a9fced39 | b6f966f9a9fced39 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `quick_check[runs/web-v1/state.db]` | ok | ok | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `rows[runs/web-v1/state.db]` | 124 | 124 | tables=9 diff=— |
| PASS | `tables[runs/web-v1/state.db]` | ["approvals", "audit_index", "dead_letters", "id_sequence", "idempotency", "journal", "st… | ["approvals", "audit_index", "dead_letters", "id_sequence", "idempotency", "journal", "st… | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `sha256[runs/web-v1/review.db]` | 36726fa060022239 | 36726fa060022239 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `quick_check[runs/web-v1/review.db]` | ok | ok | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `rows[runs/web-v1/review.db]` | 23 | 23 | tables=3 diff=— |
| PASS | `tables[runs/web-v1/review.db]` | ["review_tasks", "reviews", "revisions"] | ["review_tasks", "reviews", "revisions"] | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `sha256[runs/web-v1/api.db]` | b81e483568fc5017 | b81e483568fc5017 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `quick_check[runs/web-v1/api.db]` | ok | ok | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `rows[runs/web-v1/api.db]` | 6 | 6 | tables=3 diff=— |
| PASS | `tables[runs/web-v1/api.db]` | ["api_idempotency", "api_pending", "api_tasks"] | ["api_idempotency", "api_pending", "api_tasks"] | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `sha256[controlplane/state/state.db]` | 960c9017101c0800 | 960c9017101c0800 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `quick_check[controlplane/state/state.db]` | ok | ok | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `rows[controlplane/state/state.db]` | 5 | 5 | tables=9 diff=— |
| PASS | `tables[controlplane/state/state.db]` | ["approvals", "audit_index", "dead_letters", "id_sequence", "idempotency", "journal", "st… | ["approvals", "audit_index", "dead_letters", "id_sequence", "idempotency", "journal", "st… | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\state\… |
| PASS | `sha256[C:/Users/ASUS/Desktop/agent开发项目/harness-v1/../s3-eval/s3-eval-set-v2.jsonl]` | 309533623d2a541b | 309533623d2a541b | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\corpus… |
| PASS | `sha256[C:/Users/ASUS/Desktop/agent开发项目/harness-v1/../s3-eval/s3-regression-set.jsonl]` | bdb9101579989be0 | bdb9101579989be0 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\corpus… |
| PASS | `sha256[C:/Users/ASUS/Desktop/agent开发项目/harness-v1/../s3-eval/_wp10_index/index/corpus-combined.jsonl]` | 71fea66ad2c4207a | 71fea66ad2c4207a | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\corpus… |
| PASS | `sha256[policy/policy.yaml]` | 7609fb57b27b0d05 | 7609fb57b27b0d05 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[policy/tools.yaml]` | b3ea8f256f662df3 | b3ea8f256f662df3 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[policy/policy.rules.json]` | d7c2022b5b88ba6d | d7c2022b5b88ba6d | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[policy/opa.rego]` | 423a3ff4de818910 | 423a3ff4de818910 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[policy/opa.meta.json]` | d93a3f54286e9a1b | d93a3f54286e9a1b | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[eval/thresholds.yaml]` | aacc868af22abdac | aacc868af22abdac | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[obs/budgets.yaml]` | 4c8e3ea1977fc102 | 4c8e3ea1977fc102 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[ops/capacity.yaml]` | 3e1c961a91245109 | 3e1c961a91245109 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[pytest.ini]` | c664d620747c7530 | c664d620747c7530 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[requirements-m1.txt]` | a298729adf48e97a | a298729adf48e97a | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[deploy/gov.env.example]` | cc8a9a899e89d903 | cc8a9a899e89d903 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[deploy/systemd/gov-api.service]` | c223678b9ad67a9a | c223678b9ad67a9a | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[deploy/systemd/gov-opa.service]` | 599218f36b831033 | 599218f36b831033 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[doc/env-2026-11-27.md]` | ebfb06f823246df0 | ebfb06f823246df0 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[_wp4_e195/version-freeze.md]` | 12dcbf5cfdb69493 | 12dcbf5cfdb69493 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\config… |
| PASS | `sha256[C:/Users/ASUS/.dsh/AGENTS.md]` | 83f0c416679bce3b | 83f0c416679bce3b | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/desktop/compatibility.json]` | f1fd4b451f6b11de | f1fd4b451f6b11de | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/desktop/cordis.patch.yml]` | 3d74d1024aee0eec | 3d74d1024aee0eec | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/desktop/cordis.yml]` | c300dcf2ebc5f020 | c300dcf2ebc5f020 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/desktop/package.json]` | ad42e65fd6fe05df | ad42e65fd6fe05df | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/desktop/pnpm-lock.yaml]` | b81f6801321e6789 | b81f6801321e6789 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/desktop/pnpm-workspace.yaml]` | ae7c5b68e2f15752 | ae7c5b68e2f15752 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/desktop/.dsh-market/discovery-compatibility-v1.json]` | 2677121c25fc14c2 | 2677121c25fc14c2 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/desktop/.dsh-market/state.json]` | a6d9fa86f90ca35e | a6d9fa86f90ca35e | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/ecommerce-test/cordis.patch.yml]` | ef189a8c27db6d63 | ef189a8c27db6d63 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/ecommerce-test/cordis.yml]` | c300dcf2ebc5f020 | c300dcf2ebc5f020 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/ecommerce-test/package.json]` | 7594e1cf9707a808 | 7594e1cf9707a808 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/ecommerce-test/pnpm-lock.yaml]` | cc275518c8292f47 | cc275518c8292f47 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/ecommerce-test/pnpm-workspace.yaml]` | ae7c5b68e2f15752 | ae7c5b68e2f15752 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/headless/cordis.patch.yml]` | ef189a8c27db6d63 | ef189a8c27db6d63 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/headless/cordis.yml]` | c300dcf2ebc5f020 | c300dcf2ebc5f020 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/headless/package.json]` | 563c0b6082748a6e | 563c0b6082748a6e | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/headless/pnpm-workspace.yaml]` | ae7c5b68e2f15752 | ae7c5b68e2f15752 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/web/cordis.patch.yml]` | ef189a8c27db6d63 | ef189a8c27db6d63 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/web/cordis.yml]` | c300dcf2ebc5f020 | c300dcf2ebc5f020 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/web/package.json]` | 035499cacf65bf02 | 035499cacf65bf02 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/web/pnpm-lock.yaml]` | f67e4f6a71479ce5 | f67e4f6a71479ce5 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/web/pnpm-workspace.yaml]` | ae7c5b68e2f15752 | ae7c5b68e2f15752 | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `sha256[C:/Users/ASUS/.dsh/profiles/web/.dsh-market/state.json]` | 826ea01ff9be36ec | 826ea01ff9be36ec | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\profil… |
| PASS | `verify_chain[control]` | true | true | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\chain\… |
| PASS | `verify_chain[review]` | true | true | C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp11_ops\drill\restore-20261130T231301\chain\… |

> `verify_chain` 口径：复用 `obs/alerts.py` 的只读取链函数，对备份里的 `audit.jsonl` / `review_audit.jsonl` 单链文件重新验链，不写回任何文件。
