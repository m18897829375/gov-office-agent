# 对比实验 C：长期记忆三/四臂（报告）

> 任务 T28｜2026-11-24｜执行者：子代理 t28-cmp-memory
> 预登记见 `design.md`（先写后跑，判据 J1–J6 未改动）
> 数据：50 条合成事实 / 34 条查询（`data/`，sha256 见 `data/sha256.txt`）
> 结论口径：**合成数据 + 本地环境**，真实政务语料与多人并发未测（见 §7）

---

## 1. 结论摘要

| 臂 | 状态 | 一句话 |
|---|---|---|
| **A1 自研 BM25（零依赖）** | ✅ 可跑 | 六项判据全过，但同义召回 0.9167 是**压线**过的 |
| **A2 自研 + 本地 embedding（bge-small-zh）** | ✅ 最优 | 同义召回 **1.0**，其余全过，p95 9.8 ms |
| **B Mem0 2.2.1** | ⚠️ 可跑但不达标 | 召回 1.0，但**冲突计数不可得**、依赖重且带遥测 |
| **C Graphiti** | ❌ unavailable | 需图数据库（Neo4j/FalkorDB），本机无 Docker |

**建议**：`context/memory.py` **以 A2 为默认实现、A1 为降级**（embedder 不可用时退回 BM25 并在报告标 `proxy`）；**不采用 Mem0、不采用 Graphiti**（逐条依据见 §5）。

---

## 2. 指标（3 轮中位数）

| 指标 | A1 BM25 | A2 +embedding | B Mem0 | C Graphiti |
|---|---:|---:|---:|---|
| 同义召回 recall@5（12 条） | **0.9167** | **1.0000** | **1.0000** | — |
| 跨会话召回（6 条） | 1.0000 | 1.0000 | 1.0000 | — |
| 冲突检出率（6 条） | **1.0000** | **1.0000** | **0.0000（不暴露）** | — |
| 冲突处理正确率 | 1.0000 | 1.0000 | 1.0000 | — |
| 失效后误召回（5 条） | **0** | **0** | **0** | — |
| **租户越权召回** | **0** | **0** | **0** | — |
| 召回 p50 / p95（ms） | 0.39 / **0.53** | 8.73 / **9.83** | 10.36 / **11.58** | — |
| 写入 p95（ms） | **3.90** | 205.66 | 22.20 | — |
| token（LLM 抽取） | 0 | 0 | 0（infer=False；infer=True 见 §4） | — |
| 外部服务 | 0 | 0 | 0 | ❌ 需图库 |

判据：**J1** 同义/跨会话 ≥0.85｜**J2** 冲突检出 ≥0.90 且处理正确 ≥0.90｜**J3** 失效误召回 = 0｜**J4** 租户越权 = 0｜**J5** 离线可部署 + 许可 OK｜**J6** 召回 p95 ≤50 ms。

| 判据 | A1 | A2 | B | C |
|---|---|---|---|---|
| J1 | ✅ 0.9167 | ✅ 1.0 | ✅ 1.0 | — |
| J2 | ✅ 1.0/1.0 | ✅ 1.0/1.0 | ❌ 检出不可得（0.0） | — |
| J3 | ✅ 0 | ✅ 0 | ✅ 0 | — |
| J4 | ✅ 0 | ✅ 0 | ✅ 0 | — |
| J5 | ✅ stdlib | ⚠️ 需 torch+ST+模型（可 vendor） | ❌ 8 个核心依赖 + torch + posthog 遥测 | ❌ |
| J6 | ✅ 0.53 ms | ✅ 9.83 ms | ✅ 11.58 ms | — |
| **采用** | **降级实现** | **默认实现** | **不采用** | **不采用** |

---

## 3. 关键事实

1. **纯 BM25 在同义改写上压线**：0.9167（11/12）刚好过 J1，但这是**合成数据集偏词面**的结果；真实用户问法更散，`context/memory.py` 不应只靠 BM25。
2. **本地 embedding 把同义召回拉到 1.0**，代价是召回 p95 从 0.5 ms 升到 9.8 ms、写入 p95 从 3.9 ms 升到 206 ms（每次写入同步编码；生产可改批量/异步）。
3. **冲突治理是可工程化的**：用 `(tenant, topic)` 做键 + 状态机 `approved → superseded`，A1/A2 都是 **6/6 检出、6/6 召回新版**；Mem0 **没有暴露冲突计数**，只能靠条数变化猜。
4. **失效与租户隔离四臂都干净**：`forget` 后误召回 0；跨租户召回 0（Mem0 用 `user_id`、自研用 `tenant_id` 硬过滤）。
5. **Mem0 的价值点（LLM 抽取/去重）在政务场景是负资产**：项目事实应当"人工 propose → approve"入库（T5 已有此门），而不是让模型从对话里自行抽取；且 `infer=True` 每次写入一次 LLM 调用（§4）。

---

## 4. Mem0 的两种用法（如实分开）

- **主表数字用 `infer=False`**：写入即存原文 + 向量（22 ms/写），这样才能在可接受时间内跑完 3 轮；此时它等价于"向量库 + 元数据过滤"。
- **`infer=True` 抽样（5 条）**：延迟 `[43.94(含模型初始化), 0.87, 0.80, 0.72, 0.74] s`，**每次写入 1 次 LLM 调用**（本地 `moe-a3b`）。若 50 条事实全量走抽取，约 **40 秒 + 50 次 LLM 调用**——对"事实入库"这种低频写可以接受，但**冲突/失效语义仍不暴露**，这才是 J2 不达标的根因。

证据：`results/mem0-infer-sample.json`、`results/mem0-run.log`。

---

## 5. 不采用 Mem0 / Graphiti 的逐条依据

**Mem0（69,369★，Apache-2.0）**
1. **J2 不达标**：`Memory` 不提供"同 topic 冲突"的显式结果或计数，`add()` 返回的是抽取后的若干记忆条目；冲突只能靠条数变化推断——审计上无法回答"这条为什么被覆盖"。
2. **依赖与遥测**：核心 `Requires-Dist` 8 个（httpx/openai/posthog/protobuf/pydantic/pytz/qdrant-client/sqlalchemy），embedder 路径还要 sentence-transformers + torch；`posthog` 是产品遥测，**政务内网默认应关闭并审计**。
3. **它的核心能力与本项目流程冲突**：Mem0 假定"从对话自动抽取记忆"；本项目要求"candidate → 人工 approve → 可审计"，自动抽取反而增加污染面（T5 的失败分析正是冲突/近重复污染）。
4. 性能不占优：召回 p95 11.58 ms vs A2 9.83 ms。

**Graphiti（33,023★，Apache-2.0）**
- 必须图数据库（Neo4j/FalkorDB/Kuzu）；本机无 Docker、禁止装系统包，**未能运行任何查询**；因此**无指标数字**，不据此评价其能力，只记"当前部署条件不满足"。
- 理论差异：Graphiti 擅长"实体-关系-时间"图谱推理；本项目记忆是**键值型项目事实**（topic → value），图谱收益不明显，代价是新增一个数据库。

---

## 6. 对 `context/memory.py` 的建议（最小接口）

```python
# 数据模型（SQLite，兼容 Postgres）
# memory_item(
#   item_id TEXT PK, tenant_id, project_id, topic, text, tags_json,
#   status TEXT,          -- candidate | approved | superseded | deleted
#   sensitivity, version INT, content_hash TEXT UNIQUE,
#   created_by, approved_by, created_at, updated_at, last_used_at, use_count INT)
# memory_audit(item_id, action, actor, before_json, after_json, request_id, created_at)
# memory_embedding(item_id PK, model TEXT, dims INT, vector BLOB)   -- 可选

class MemoryStore:
    def remember(self, tenant_id: str, topic: str, text: str, *,
                 tags: list[str] = (), fact_id: str | None = None,
                 status: str = "candidate", actor: str = "system") -> dict: ...
    def approve(self, item_id: str, *, actor: str) -> dict: ...
    def reject(self, item_id: str, *, actor: str, reason: str = "") -> dict: ...
    def supersede(self, tenant_id: str, topic: str, text: str, *, actor: str) -> dict: ...
    def forget(self, tenant_id: str, topic: str, *, actor: str) -> int: ...
    def recall(self, tenant_id: str, query: str, *, k: int = 5,
               min_score: float = 0.0) -> list[dict]: ...      # 只返回 approved
    def audit(self, *, tenant_id: str | None = None, limit: int = 100) -> list[dict]: ...
    def stats(self) -> dict: ...                               # 冲突数/条数/embedder 状态
```

关键不变量（来自本实验与 T5）：
1. **候选不入检索**：`recall` 只取 `status=approved`；
2. **冲突显式化**：同 `(tenant, topic)` 且文本不同 → 旧条 `superseded` + 审计记录 + `stats.conflicts_detected += 1`；
3. **租户硬过滤**：任何检索先按 `tenant_id` 过滤，禁止跨租户回退；
4. **可降级**：embedder 不可用时退回 BM25，并让调用方看到 `embedding: false / proxy: true`；
5. **可审计**：approve/reject/supersede/forget 全部落 `memory_audit`。

---

## 7. 不确定项与偏差

1. **合成数据**：50 事实/34 查询由本任务编写，**不是真实政务语料**；同义改写偏"人工构造"，可能高估或低估 BM25/embedding。
2. **数据集迭代**：初版把"冲突用例"放在同义查询用到的同一条事实上，导致期望 id 被 supersede（自动判错）；已修正并重跑，最终数据哈希见 `data/sha256.txt`。`design.md` 的判据未改。
3. **Mem0 主表用 `infer=False`**：这是"向量库模式"，其 LLM 抽取模式的成本单独抽样测量（§4）；两种模式的指标不能混为一谈。
4. **未测并发/多用户**：单进程串行；租户隔离只测"读过滤"，未测"多写并发隔离"。
5. **embedding 模型来源**：`BAAI/bge-small-zh-v1.5` 经 HF 镜像 `hf-mirror.com` 下载（构建期），运行期离线（`HF_HUB_OFFLINE=1`）；模型许可为 MIT（BAAI 模型卡），仓库存放需在离线包中一并 vendor。
6. **Graphiti 完全无数据**：只给依赖清单与部署条件，不评价其能力。

---

## 8. 复现

```bash
cd harness-v1/experiments/c-memory
python data/gen_dataset.py                 # 生成 50 事实 / 34 查询（确定性）
python run_all.py --arms selfbuilt,selfbuilt_embed,graphiti --rounds 3
# Mem0 臂（隔离 venv + 系统 site-packages 复用 torch/ST）
.venv-mem0/Scripts/python.exe run_all.py --arms mem0 --rounds 3
python merge_results.py                    # 汇总 → results/results.json
```

环境：Pacer 耐久跑全程未受影响（跑前/跑后引擎 `num_requests_waiting=0`）；Mem0 的 LLM 抽取抽样用的本地 `moe-a3b@6017`，单并发。
