# M6-c 路由矩阵（实跑，非示意）

生成方式：`python api/evidence/gen_routing_matrix.py`（生产代码零改动，全部用闭包桩）。

## 1. 注册表

- 默认配置启用模型：['moe-a3b']（备 `moe-a3b-backup` enabled=false）
- 演练配置启用模型：['moe-a3b', 'moe-a3b-backup']
- 默认配置指纹：`sha256:4c69ba180f5f74cb…`

## 2. 候选过滤（密级 fail-closed）

- 主体密级 `public` → 候选 ['moe-a3b', 'moe-a3b-backup']
- 主体密级 `internal` → 候选 ['moe-a3b', 'moe-a3b-backup']
- 主体密级 `sensitive` → 候选 ['moe-a3b']
- 主体密级 `secret` → 候选 ['moe-a3b']
- 显式请求备模型 + secret → `403 clearance_exceeded`
- 显式请求已禁用模型 → `503 model_unavailable`
- 显式请求未知模型 → `400 invalid_request`

## 3. 切换与熔断

- 主模型 connection 失败 → served_by=`backup`、attempts=[{'model': 'main', 'status': 'failed', 'error_kind': 'connection', 'latency_ms': 0}, {'model': 'backup', 'status': 'ok', 'error_kind': None, 'latency_ms': 0}]
- 主模型 4xx → `upstream_unavailable`、failover=False、尝试=['main']
- 连续 2 次 5xx 后 main 熔断状态：`open`
- open 期间 → served_by=`backup`、attempts=[{'model': 'main', 'status': 'skipped_circuit_open', 'error_kind': None, 'latency_ms': 0}, {'model': 'backup', 'status': 'ok', 'error_kind': None, 'latency_ms': 0}]
- 冷却 31s 后 half-open 探测 → served_by=`main`、main 状态=`closed`

## 4. API 面（TestClient，未启端口）
- `/v1/healthz`.router = `{'mode': 'failover', 'ready': True, 'active': 'moe-a3b', 'models': 1, 'models_config_fingerprint': 'sha256:4c69ba180f5f74cbee05874de6a221f2d894574047e4c9e55598bc284a11c92a'}`
- `/v1/models` → active=`moe-a3b`、models=[('moe-a3b', 'primary', 'closed')]
- `POST /v1/tasks` → 201、model=`moe-a3b`、fingerprints.models_config=`sha256:4c69ba180f5f74cb…`

## 5. 未验证 / 已知边界

- 没有第二台真实 vLLM：备模型的**端到端**切换未在真实端点上验证（切换语义由闭包桩覆盖）；
- `timeout_ms` 目前只进注册表与响应，API 不直接调用模型，超时由 DSH/客户端承担；
- 成本归因（`cost_per_1k_*`）字段保留但未参与路由（N 子系统落地后再接）。
