# 检索栈纳入部署包（WP4-5）

> 目标：把 **LightRAG + 本地 embedding（bge-small-zh-v1.5）** 与 **Milvus（Docker, `storageType=local`）**
> 纳入离线部署口径。本文给的是**可直接照抄的步骤**，并如实标注每一步的**实装状态**。
>
> 状态口径（不要混）：**"步骤给全"≠"已实装"**。下面第 0 节先把边界说清楚。

## 0. 结论先行（实装状态）

| 组件 | 状态 | 阻塞/缺口 |
|---|---|---|
| LightRAG（pip 离线装） | **步骤完整，未实装** | 当前 `deploy/bundle/wheels-linux-cp312` 只有 29 个**控制面** wheel，**没有** lightrag 及其依赖；需在构建期（有网）单独拉一套 `wheels-retrieval/`。见 §2 |
| bge-small-zh-v1.5（本地 embedding） | **步骤完整，未实装** | 模型文件（≈95 MB，`pytorch_model.bin` 或 `model.safetensors`）需随包冷拷；构建期用 `HF_ENDPOINT=https://hf-mirror.com` 拉一次，运行期零外网 |
| Milvus standalone（Docker） | **BLOCKED：需 Docker 的环境** | 目标机 `docker`/`dockerd` **均不存在**、`/var/run/docker.sock` 不存在（实测：`command -v docker` → MISSING）。没有 Docker daemon 就**无法实跑**，本文不写成"已完成" |
| 替代口径：NanoVectorDB 文件索引 | **可用（纯 Python，无需 Docker）** | LightRAG 自带 `NanoVectorDBStorage`，落盘到本地目录；小规模（≤10 万 chunk）足够。见 §5 |

> 一句话：**检索栈今天可以"按文档装"，但没有进现有离线包**；Milvus 这条腿在目标机上是
> 硬阻塞（缺 Docker），生产若强依赖 Milvus 就必须先给目标机一套可用的 Docker daemon
> （或改用裸机 Milvus/外部 Milvus 服务）。

## 1. 为什么控制面不受影响

检索栈属于**工具侧能力**（`sandbox/egress_proxy` + MCP 工具），不是 `serve_api` 的启动依赖：
- `deploy/serve_api.py` 的启动链不 import lightrag / pymilvus；
- 缺检索时服务照常起（本轮实测 `/v1/healthz` 200，`tools:5`），只是检索类工具不可用；
- 所以检索栈可以**后装**，不必阻塞控制面上线。

## 2. 构建期（有网机器，一次性）：拉 wheel + 模型

```bash
# 0) 约 1.2–1.8 GB 磁盘；python 3.12（与生产 venv 同版本）
mkdir -p retrieval/wheels-linux-cp312 retrieval/models && cd retrieval

# 1) 依赖清单（版本以控制面兼容为准；lightrag-hku 的精确版本装完写回本文）
cat > requirements-retrieval.txt <<'REQ'
lightrag-hku>=1.4,<2
nano-vectordb>=0.0.4
sentence-transformers>=3.0
torch>=2.4            # CPU 轮子；有 GPU 才换 cu12x
transformers>=4.44
numpy>=1.26
tiktoken>=0.7
networkx>=3.2
tenacity>=8.2
REQ

# 2) 只拉 manylinux + cp312 的二进制轮子（不要 sdist，离线装不了）
pip download -r requirements-retrieval.txt \
  -d wheels-linux-cp312 \
  --only-binary=:all: \
  --platform manylinux2014_x86_64 --python-version 312 --implementation cp --abi cp312

# 3) 本地 embedding 模型（构建期联网，运行期不再联网）
export HF_ENDPOINT=https://hf-mirror.com
huggingface-cli download BAAI/bge-small-zh-v1.5 \
  --local-dir models/bge-small-zh-v1.5 \
  --include "*.json" "*.txt" "*.safetensors" "*.bin" "1_Pooling/*"

# 4) 校验清单 + 打包
( cd . && find wheels-linux-cp312 models -type f -print0 | xargs -0 sha256sum > checksums-retrieval.txt )
tar czf retrieval-bundle.tgz wheels-linux-cp312 models checksums-retrieval.txt requirements-retrieval.txt
sha256sum retrieval-bundle.tgz
```

## 3. 运行期（目标机，断网）：安装

```bash
# 1) 传包（离线介质）
scp -P 19130 retrieval-bundle.tgz root@<host>:/root/
cd /root && tar xzf retrieval-bundle.tgz -C /root/retrieval
cd /root/retrieval && sha256sum -c checksums-retrieval.txt | tail -3      # 必须全 OK

# 2) 装进**独立 venv**（不要污染 /root/gov/venv）
/root/miniconda3/envs/vllm/bin/python -m venv /root/retrieval/venv
/root/retrieval/venv/bin/pip install --no-index --find-links ./wheels-linux-cp312 \
  -r requirements-retrieval.txt

# 3) 断网自检（与 WP4 的断网口径一致：LD_PRELOAD 掐 connect()）
LD_PRELOAD=/root/nonet/nonet.so /root/retrieval/venv/bin/python - <<'PY'
import lightrag, sentence_transformers, nano_vectordb
print("lightrag", getattr(lightrag, "__version__", "?"))
m = sentence_transformers.SentenceTransformer("/root/retrieval/models/bge-small-zh-v1.5")
print("embed dim =", m.get_sentence_embedding_dimension())   # 期望 512
PY
```

> **注意（防幻觉）**：LightRAG 的本地 embedding 后端名随版本变化（`EMBEDDING_BINDING`
> 在不同版本里可能是 `huggingface` / `sentence-transformers` / `ollama`）。装完先看
> `python -c "import lightrag.llm as l; print(dir(l))"` 与本版本 `lightrag/llm/*.py` 的
> binding 表，再写死 env，**不要照抄网上的旧值**。

```bash
# 4) 运行期 env（写进 /etc/gov/retrieval.env，不给 gov-api 用）
LIGHTRAG_DIR=/var/lib/lightrag
EMBEDDING_BINDING=<按上一步确认>
EMBEDDING_MODEL=/root/retrieval/models/bge-small-zh-v1.5
EMBEDDING_DIM=512
LIGHTRAG_VECTOR_STORAGE=NanoVectorDBStorage      # 无 Docker 时的默认口径
LIGHTRAG_KV_STORAGE=JsonKVStorage
LIGHTRAG_GRAPH_STORAGE=NetworkXStorage
HF_HUB_OFFLINE=1
TRANSFORMERS_OFFLINE=1
```

## 4. Milvus（Docker, `storageType=local`）——**需 Docker 的环境**

### 4.1 目标机实测（为什么标 BLOCKED）

| 检查 | 结果 |
|---|---|
| `command -v docker` | **MISSING** |
| `command -v dockerd` | **MISSING** |
| `/var/run/docker.sock` | 不存在 |

→ 不是"没起 daemon"，是**根本没装**。以下步骤必须在**具备 Docker 的环境**执行，本机未执行。

### 4.2 装（有 Docker 的机器上）

```bash
# 1) 构建期在有网机器上拉镜像并导出（离线机不能 docker pull）
docker pull milvusdb/milvus:v2.4.15
docker save milvusdb/milvus:v2.4.15 -o milvus-v2.4.15.tar
sha256sum milvus-v2.4.15.tar > milvus-v2.4.15.tar.sha256

# 2) 目标机（离线）导入
docker load -i milvus-v2.4.15.tar

# 3) 起 standalone：嵌入式 etcd + 本地文件存储（storageType=local）
docker run -d --name milvus-standalone \
  -e ETCD_USE_EMBED=true \
  -e ETCD_DATA_DIR=/var/lib/milvus/etcd \
  -e ETCD_CONFIG_PATH=/milvus/configs/advanced/etcd.yaml \
  -e COMMON_STORAGE_TYPE=local \
  -e COMMON_STORAGE_PATH=/var/lib/milvus/data \
  -v /var/lib/milvus:/var/lib/milvus \
  -p 127.0.0.1:19530:19530 -p 127.0.0.1:9091:9091 \
  --health-cmd="curl -f http://localhost:9091/healthz || exit 1" \
  --health-interval=30s --health-retries=3 \
  milvusdb/milvus:v2.4.15 standalone

# 4) 冒烟（必须是 200 / OK）
curl -fsS http://127.0.0.1:9091/healthz
curl -fsS http://127.0.0.1:9091/metrics | head
docker logs --tail 50 milvus-standalone
```

要点：
- `COMMON_STORAGE_TYPE=local` + `COMMON_STORAGE_PATH` 落本地盘（不用 S3/MinIO，离线合规）；
- `ETCD_USE_EMBED=true` 省掉独立 etcd 容器（3 容器→1 容器）；
- 端口**只绑 127.0.0.1**，不对外。

### 4.3 接进 LightRAG

```bash
LIGHTRAG_VECTOR_STORAGE=MilvusVectorDBStorage
MILVUS_URI=http://127.0.0.1:19530
MILVUS_DB_NAME=lightrag
MILVUS_COLLECTION_PREFIX=gov
```

## 5. 替代口径：NanoVectorDB 文件索引（无 Docker 也能跑）

| 维度 | Milvus | NanoVectorDB |
|---|---|---|
| 依赖 | Docker daemon + 镜像 | 纯 Python 包（`nano-vectordb`） |
| 存储 | 本地盘（`COMMON_STORAGE_TYPE=local`） | 单文件 JSON/二进制，落 `$LIGHTRAG_DIR` |
| 规模 | 百万级+ | 十万级 chunk 够用（本场景：5 类文档、万级 chunk） |
| 运维 | 容器生命周期管理 | 文件备份即备份 |
| 离线合规 | 镜像需 `docker save/load` | wheel 即可 |

建议：**一期用 NanoVectorDB 上线**（零阻塞），把 Milvus 作为"检索量上量后"的升级项；
升级时只换 storage backend，LightRAG 上层不变。

## 6. 待办（按优先级）

1. **P0**：在构建机按 §2 生成 `retrieval-bundle.tgz`，把 sha256 写进部署清单（当前缺失）。
2. **P0**：把 §3 的安装/自检步骤并入 `install.sh`（`--with-retrieval` 开关，失败不阻断控制面）。
3. **P1**：目标机若必须上 Milvus → 先解决 Docker 安装（需要内核/权限支持），再多带一个镜像 tar。
4. **P1**：用 5 份评测夹具做一次"装前/装后"检索质量对比，写进评测报告。
