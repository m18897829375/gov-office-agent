# Postgres 切换（P1-01 / ⑤）：**未完成**，以下是实测现状、阻塞与步骤

> **结论先行：没有切换，也没有假装切换。**
> 当前运行形态仍是 SQLite（`state.db`）+ NDJSON（`journal.ndjson` / `audit.jsonl`）。
> 本文件记录：任务书前提的实测修正、真实阻塞点、可执行的切换步骤与验收清单。
> 原始取证：`_wp11_gw/raw/postgres-env.txt`（命令与输出）。

## 1. 任务书前提的实测修正（重要）

任务书写“本机无 Postgres，列为阻塞”。**实测不是这样**：

| 事实 | 证据 |
|---|---|
| 本机装有 PostgreSQL 17/18 服务，且 17 与 18 正在运行 | `Get-Service *postgre*`：`postgresql-x64-17 Running`、`postgresql-x64-18 Running` |
| 5432 端口可建立 TCP 连接 | `Test-NetConnection 127.0.0.1:5432` → `TcpTestSucceeded=True` |
| 有 psql 客户端 | `psql --version` → `psql (PostgreSQL) 18.3` |
| 有 Python 驱动 | `psycopg2=True`、`asyncpg=True` |
| 但**没有可用凭据**：`pg_hba.conf` 对 127.0.0.1 要求 `scram-sha-256`，本会话无口令 | `psql -w ...` → `fe_sendauth: no password supplied`（exit 2） |
| 仓库没有 compose / 迁移 / schema SQL | `docker-compose*.yml`、`*.sql` 搜索结果为空 |
| 没有数据库 URL 环境变量 | `DATABASE_URL=[]`、`GOV_DATABASE_URL=[]` |

因此阻塞点不是“没有 Postgres 二进制”，而是：

1. **没有本项目可用的数据库、角色与口令**（不能也不应该去猜/爆破本机既有实例口令，
   更不应改 `pg_hba.conf` 或动用户的 PEM/其他项目库）；
2. **代码是 SQLite 专用的**（见 §2），“只换 URL”在当前实现里连入口都没有；
3. 没有经过评审的切换方案/回滚方案（本文件只是提案，未执行）。

## 2. 代码现状：SQLite 写死在实现里

`src/gov_harness/state.py`：

```python
# L204-212
def __init__(self, db_path: str | Path, clock: Clock) -> None:
    self.db_path = Path(db_path)
    self.db_path.parent.mkdir(parents=True, exist_ok=True)   # URL 没有 parent 目录
    self.engine = create_engine(
        f"sqlite:///{self.db_path.as_posix()}",              # 硬编码方言
        connect_args={"check_same_thread": False},           # 仅 SQLite 有意义
    )

# L215-220：SQLite PRAGMA
cur.execute("PRAGMA journal_mode=WAL"); ...
```

其他 SQLite 方言点：

- `state.py` L253-256、L269-271：`INSERT OR IGNORE INTO id_sequence ...`（Postgres 用
  `ON CONFLICT (kind) DO NOTHING`）；
- `JournalRow.id` 是 `Integer primary key autoincrement`，SQLite 的 rowid 自增与
  Postgres identity/sequence 的端口语义不同；`journal.record()` 依赖
  “文件里的 id == DB 返回的 id”做 fail-closed 对齐；
- 全部调用方以**文件路径**传参：`build_runtime(root)` → `StateStore(root/"state.db")`
  （`cli.py:133`），API/测试/演练也按路径构造；没有 `--state-url` 之类入口；
- `audit.py` / `journal.py` 的 NDJSON 仍是文件（这层与 DB 无关，可保留）。

结论：**“换 URL”本身也没兑现**——需要先做构造器/方言重构，而不是改一行字符串。

## 3. 建议的切换步骤（未执行）

### 3.1 环境与凭据（需要用户/DBA 提供，agent 不自作主张）

1. 由 DBA 创建独立库与角色（示例）：
   ```sql
   CREATE ROLE gov_harness LOGIN PASSWORD '<from-secret-store>';
   CREATE DATABASE gov_harness OWNER gov_harness;
   ```
2. 口令只经环境变量/密钥管理注入（`GOV_STATE_URL`），**不写进仓库**；
3. 网络：仅本机/内网；不向公网暴露 5432。

### 3.2 代码改造（建议一个 PR 完成）

1. `StateStore` 增加 `from_url(url, clock)`，保留 `StateStore(path, clock)` 作为
   兼容壳（内部拼 `sqlite:///`）；
2. 方言分支：
   - URL 以 `sqlite:` 开头才注册 PRAGMA 监听；
   - `INSERT OR IGNORE` 改为 SQLAlchemy 方言无关的 upsert（SQLite `ON CONFLICT DO NOTHING`
     / Postgres 同名语法）；
   - `JournalRow.id` 显式 `Identity()`（Postgres）/`autoincrement`（SQLite）；
3. `build_runtime` 增加 `state_url: str | None = None`；设置时用 `from_url`，
   否则维持文件路径（**默认行为不变**，既有测试不动）；
4. 数据迁移脚本：从 SQLite 9 张表导出 → 按外键顺序导入 Postgres；`journal` 保持
   id 顺序；迁移后校验行数/摘要；
5. 连接池：`pool_pre_ping=True`、合理 `pool_size`；长事务走短会话；
6. 迁移工具：引入 Alembic（或最小 `schema.sql` + `alembic stamp`），
   **禁止**生产用 `create_all` 作为唯一迁移手段。

### 3.3 部署（compose 示例，仓库当前没有）

```yaml
services:
  postgres:
    image: postgres:17
    environment:
      POSTGRES_DB: gov_harness
      POSTGRES_USER: gov_harness
      POSTGRES_PASSWORD_FILE: /run/secrets/gov_db_password
    volumes: ["pgdata:/var/lib/postgresql/data"]
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U gov_harness -d gov_harness"]
      interval: 5s
  harness:
    environment:
      GOV_STATE_URL: postgresql+psycopg2://gov_harness@postgres:5432/gov_harness
    depends_on:
      postgres: { condition: service_healthy }
volumes: { pgdata: {} }
```

### 3.4 切换与回滚

- 切换：停写 → 迁移 → 校验 → 切 `GOV_STATE_URL` → 冒烟 → 开写；
- 回滚：保留 SQLite 快照与迁移前 `state.db`，切回文件路径即可；
  **迁移后的 Postgres 写入不会自动回流**，回滚窗口内需接受数据分叉或做反向导出；
- 灰度：先只读流量/影子写，再全量。

## 4. 验收清单（切换时必须逐条打勾）

- [ ] `tests/test_state.py`、`test_recovery.py`、`test_gateway.py`、`test_compensation.py`
      在 Postgres 上全绿（当前只在 SQLite 上验证）；
- [ ] 崩溃恢复演练 `tools/crash_recovery_drill.py` 在 Postgres 上复跑：
      `duplicate_side_effects=0`、`journal_pending_after_resume=0`、`audit_chain_ok=true`；
- [ ] 幂等：同参两次 → 1 行 `tool_calls`（复用 call_id）、0 重复副作用；
- [ ] `id_sequence` 跨重启不回退，并发分配无重号；
- [ ] `journal` 文件 id 与 DB id 对齐（多写者仍 fail-closed）；
- [ ] 审计链 `verify_chain()` 完整；`audit_index` 行数与 JSONL 一致；
- [ ] 迁移行数对账（9 张表逐表 `count(*)`）；
- [ ] 回滚演练：切回 SQLite 后系统可读、可恢复；
- [ ] 连接池耗尽/数据库不可用 → fail-closed（不得静默降级到 SQLite）。

## 5. 本任务实际做了/没做什么

| 项 | 状态 |
|---|---|
| 记录本机 Postgres 实测现状 | 已做（§1 + 原始输出） |
| 审计 SQLite 专用代码点 | 已做（§2，含行号） |
| 写切换步骤/验收清单/回滚 | 已做（§3、§4，**提案，未执行**） |
| 实际建库/迁移/切 URL | **未做**（无凭据、未获授权、代码未改造） |
| Postgres 上的测试/崩溃演练 | **未做**（不能声称通过） |
