"""M6-c 多模型路由与 failover。

分两层：
- **路由单元**：候选过滤、密级 fail-closed、只对上游故障切换、4xx 不切换、熔断开合；
- **API 接线**：healthz.router、/v1/models 的 breaker、任务的 served_by 与配置指纹、
  显式 model 的三种拒绝（未知 / 已禁用 / 密级不足）。

全部离线：`call` 用闭包桩，不碰 6017、不启端口。
"""

from __future__ import annotations

import pytest
import yaml

# 先导 api_helpers：它负责把 harness-v1 与 src 加进 sys.path（其它 API 测试同此约定）
from api_helpers import HARNESS_ROOT, bearer, create_task, make_client

from api.errors import ApiError
from api.routing import (
    CircuitBreaker,
    FailoverRouter,
    ModelEntry,
    SingleModelRouter,
    UpstreamError,
)

FAILOVER_MODELS = HARNESS_ROOT / "api" / "models.failover.yaml"
DEFAULT_MODELS = HARNESS_ROOT / "api" / "models.yaml"


def _entries(*specs: tuple[str, str, bool]) -> list[ModelEntry]:
    """(id, clearance_max, enabled) → ModelEntry 列表（保持声明顺序）。"""
    return [
        ModelEntry(
            id=mid,
            base_url="http://127.0.0.1:65535/v1",
            context_window=8192,
            max_tokens=1024,
            clearance_max=cap,
            enabled=enabled,
        )
        for mid, cap, enabled in specs
    ]


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _caller(fail: dict[str, UpstreamError], ok: dict[str, str]):
    """按模型 id 决定抛错还是返回；返回的函数会记录调用次数。"""
    seen: list[str] = []

    def call(entry: ModelEntry) -> str:
        seen.append(entry.id)
        if entry.id in fail:
            raise fail[entry.id]
        return ok.get(entry.id, f"ok:{entry.id}")

    call.seen = seen  # type: ignore[attr-defined]
    return call


# ---------------------------------------------------------------------------
# 注册表装配
# ---------------------------------------------------------------------------
def test_default_models_yaml_declares_primary_and_backup() -> None:
    raw = yaml.safe_load(DEFAULT_MODELS.read_text(encoding="utf-8"))
    ids = [m["id"] for m in raw["models"]]
    assert ids == ["moe-a3b", "moe-a3b-backup"]


def test_default_router_exposes_only_enabled_models() -> None:
    router = FailoverRouter.from_path(DEFAULT_MODELS)
    assert [e.id for e in router.available()] == ["moe-a3b"]
    assert router.active().id == "moe-a3b"
    assert router.config_fingerprint.startswith("sha256:")


def test_failover_models_yaml_exposes_both() -> None:
    router = FailoverRouter.from_path(FAILOVER_MODELS)
    assert [e.id for e in router.available()] == ["moe-a3b", "moe-a3b-backup"]


def test_single_router_from_path_keeps_single_semantics() -> None:
    router = SingleModelRouter.from_path(FAILOVER_MODELS)
    assert isinstance(router, SingleModelRouter)
    assert router.active().id == "moe-a3b"


# ---------------------------------------------------------------------------
# 候选过滤（密级 fail-closed）
# ---------------------------------------------------------------------------
def test_secret_subject_only_sees_secret_capable_model() -> None:
    router = FailoverRouter(_entries(("main", "secret", True), ("backup", "internal", True)))
    assert [e.id for e in router.eligible("secret")] == ["main"]


def test_internal_subject_sees_both_in_priority_order() -> None:
    router = FailoverRouter(_entries(("main", "secret", True), ("backup", "internal", True)))
    assert [e.id for e in router.eligible("internal")] == ["main", "backup"]


def test_explicit_model_below_clearance_is_rejected_not_swapped() -> None:
    router = FailoverRouter(_entries(("main", "secret", True), ("backup", "internal", True)))
    with pytest.raises(ApiError) as excinfo:
        router.eligible("secret", requested_model="backup")
    assert excinfo.value.code == "clearance_exceeded"


def test_explicit_unknown_model_is_invalid_request() -> None:
    router = FailoverRouter.from_path(FAILOVER_MODELS)
    with pytest.raises(ApiError) as excinfo:
        router.eligible("internal", requested_model="nope")
    assert excinfo.value.code == "invalid_request"


def test_explicit_disabled_model_is_model_unavailable() -> None:
    router = FailoverRouter.from_path(DEFAULT_MODELS)
    with pytest.raises(ApiError) as excinfo:
        router.eligible("internal", requested_model="moe-a3b-backup")
    assert excinfo.value.code == "model_unavailable"


# ---------------------------------------------------------------------------
# failover 与熔断
# ---------------------------------------------------------------------------
def test_connection_error_fails_over_to_backup() -> None:
    router = FailoverRouter(_entries(("main", "secret", True), ("backup", "internal", True)))
    call = _caller({"main": UpstreamError("connection", "refused")}, {"backup": "ok"})
    result = router.run(call, "internal")
    assert result.served_by == "backup"
    assert [a.status for a in result.attempts] == ["failed", "ok"]
    assert result.attempts[0].error_kind == "connection"


def test_server_error_fails_over() -> None:
    router = FailoverRouter(_entries(("main", "secret", True), ("backup", "internal", True)))
    result = router.run(_caller({"main": UpstreamError("server_error", "500")}, {}), "internal")
    assert result.served_by == "backup"


def test_client_error_does_not_fail_over() -> None:
    router = FailoverRouter(_entries(("main", "secret", True), ("backup", "internal", True)))
    call = _caller({"main": UpstreamError("client_error", "400")}, {})
    with pytest.raises(ApiError) as excinfo:
        router.run(call, "internal")
    assert excinfo.value.code == "upstream_unavailable"
    assert excinfo.value.details["failover"] is False
    assert call.seen == ["main"]  # 备模型一次都没被叫


def test_all_models_failing_raises_upstream_unavailable() -> None:
    router = FailoverRouter(_entries(("main", "secret", True), ("backup", "internal", True)))
    call = _caller(
        {"main": UpstreamError("connection"), "backup": UpstreamError("timeout")}, {}
    )
    with pytest.raises(ApiError) as excinfo:
        router.run(call, "internal")
    assert excinfo.value.code == "upstream_unavailable"
    attempts = excinfo.value.details["attempts"]
    assert [a["status"] for a in attempts] == ["failed", "failed"]


def test_no_eligible_model_for_clearance() -> None:
    router = FailoverRouter(_entries(("backup", "internal", True)))
    with pytest.raises(ApiError) as excinfo:
        router.run(lambda e: "ok", "secret")
    assert excinfo.value.code == "model_unavailable"
    assert excinfo.value.details["reason"] == "no_eligible_model"


def test_breaker_opens_after_threshold_and_skips() -> None:
    clock = _Clock()
    router = FailoverRouter(
        _entries(("main", "secret", True)),
        breaker=CircuitBreaker(threshold=3, cooldown_s=30, clock=clock),
    )
    failing = _caller({"main": UpstreamError("connection")}, {})
    for _ in range(3):
        with pytest.raises(ApiError):
            router.run(failing, "secret")
    assert router.breaker_state()["main"]["state"] == "open"

    # open 期间：不再调用主模型，直接 503 all_circuit_open
    ok = _caller({}, {"main": "ok"})
    with pytest.raises(ApiError) as excinfo:
        router.run(ok, "secret")
    assert excinfo.value.code == "model_unavailable"
    assert excinfo.value.details["reason"] == "all_circuit_open"
    assert ok.seen == []


def test_breaker_half_open_probe_success_closes() -> None:
    clock = _Clock()
    breaker = CircuitBreaker(threshold=3, cooldown_s=30, clock=clock)
    router = FailoverRouter(_entries(("main", "secret", True)), breaker=breaker)
    for _ in range(3):
        with pytest.raises(ApiError):
            router.run(_caller({"main": UpstreamError("connection")}, {}), "secret")
    clock.now += 31  # 冷却已过
    result = router.run(_caller({}, {"main": "recovered"}), "secret")
    assert result.served_by == "main"
    assert breaker.state("main")["state"] == "closed"


def test_breaker_half_open_probe_failure_reopens() -> None:
    clock = _Clock()
    breaker = CircuitBreaker(threshold=3, cooldown_s=30, clock=clock)
    router = FailoverRouter(_entries(("main", "secret", True)), breaker=breaker)
    for _ in range(3):
        with pytest.raises(ApiError):
            router.run(_caller({"main": UpstreamError("connection")}, {}), "secret")
    clock.now += 31
    with pytest.raises(ApiError):
        router.run(_caller({"main": UpstreamError("timeout")}, {}), "secret")
    assert breaker.state("main")["state"] == "open"


def test_open_primary_records_skipped_attempt_then_backup_serves() -> None:
    clock = _Clock()
    breaker = CircuitBreaker(threshold=2, cooldown_s=60, clock=clock)
    router = FailoverRouter(
        _entries(("main", "secret", True), ("backup", "internal", True)), breaker=breaker
    )
    failing = _caller({"main": UpstreamError("connection")}, {})
    for _ in range(2):
        result = router.run(failing, "internal")
        assert result.served_by == "backup"  # 主挂了但备可用：本轮成功
    assert breaker.state("main")["state"] == "open"
    assert breaker.state("backup")["state"] == "closed"

    result = router.run(_caller({}, {"backup": "ok"}), "internal")
    assert result.served_by == "backup"
    assert result.attempts[0].status == "skipped_circuit_open"
    assert result.attempts[1].status == "ok"


# ---------------------------------------------------------------------------
# API 接线
# ---------------------------------------------------------------------------
def test_healthz_reports_router_block(rt) -> None:
    client = make_client(rt)
    body = client.get("/v1/healthz").json()
    assert body["router"]["mode"] == "failover"
    assert body["router"]["ready"] is True
    assert body["router"]["models"] == 1  # 备模型默认 disabled
    assert body["router"]["models_config_fingerprint"].startswith("sha256:")


def test_models_endpoint_lists_breaker_and_active(rt) -> None:
    client = make_client(rt)
    body = client.get("/v1/models", headers=bearer("clerk-key")).json()
    assert body["active"] == "moe-a3b"
    assert [m["id"] for m in body["models"]] == ["moe-a3b"]
    assert body["models"][0]["tier"] == "primary"
    assert body["models"][0]["breaker"]["state"] == "closed"
    assert body["config_fingerprint"].startswith("sha256:")


def test_task_records_served_by_and_models_fingerprint(rt) -> None:
    client = make_client(rt)
    created = create_task(client, "clerk-key", idem="m6c-1")
    assert created["model"] == "moe-a3b"
    assert created["fingerprints"]["models_config"].startswith("sha256:")
    fetched = client.get(f"/v1/tasks/{created['id']}", headers=bearer("clerk-key")).json()
    assert fetched["fingerprints"]["model"] == "moe-a3b"
    assert fetched["fingerprints"]["models_config"].startswith("sha256:")


def test_task_with_explicit_primary_model(rt) -> None:
    client = make_client(rt)
    created = create_task(client, "clerk-key", idem="m6c-2", model="moe-a3b")
    assert created["model"] == "moe-a3b"


def test_task_with_disabled_model_is_model_unavailable(rt) -> None:
    client = make_client(rt)
    resp = client.post(
        "/v1/tasks",
        json={"scenario": "policy_qa", "model": "moe-a3b-backup"},
        headers={**bearer("clerk-key"), "Idempotency-Key": "m6c-3"},
    )
    assert resp.status_code == 503
    assert resp.json()["error"]["code"] == "model_unavailable"


def test_task_with_unknown_model_is_invalid_request(rt) -> None:
    client = make_client(rt)
    resp = client.post(
        "/v1/tasks",
        json={"scenario": "policy_qa", "model": "nope"},
        headers={**bearer("clerk-key"), "Idempotency-Key": "m6c-4"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_request"


def test_secret_task_is_pinned_to_clearance_capable_model(rt) -> None:
    client = make_client(rt, models_path=str(FAILOVER_MODELS))
    created = create_task(client, "secret-key", idem="m6c-5")
    assert created["model"] == "moe-a3b"


def test_failover_config_lists_two_models_for_api(rt) -> None:
    client = make_client(rt, models_path=str(FAILOVER_MODELS))
    body = client.get("/v1/models", headers=bearer("internal-clerk-key")).json()
    assert [m["id"] for m in body["models"]] == ["moe-a3b", "moe-a3b-backup"]
    assert body["models"][1]["tier"] == "backup"
    assert body["models"][1]["clearance_max"] == "internal"


def test_store_migrates_legacy_tasks_table(tmp_path) -> None:
    """旧库（没有 served_by/models_config 列）打开时自动补列，不重建、不丢数据。"""
    import sqlite3

    from api.store import ApiStore

    db = tmp_path / "legacy.db"
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE api_tasks (
            task_id TEXT PRIMARY KEY, scenario TEXT NOT NULL, autonomy TEXT NOT NULL,
            budget_json TEXT NOT NULL, session_id TEXT NOT NULL, trace_id TEXT NOT NULL,
            clearance TEXT NOT NULL, created_at REAL NOT NULL
        );
        INSERT INTO api_tasks VALUES('old-1','policy_qa','approve_writes','{}','s','tr','public',1.0);
        """
    )
    conn.close()

    store = ApiStore(db)
    assert store.task_meta_get("old-1")["task_id"] == "old-1"  # 旧行仍在
    store.task_meta_put(
        "new-1",
        scenario="policy_qa",
        autonomy="approve_writes",
        budget={},
        session_id="s",
        trace_id="tr",
        clearance="public",
        served_by="moe-a3b",
        models_config="sha256:x",
    )
    meta = store.task_meta_get("new-1")
    assert meta["served_by"] == "moe-a3b"
    assert meta["models_config"] == "sha256:x"
