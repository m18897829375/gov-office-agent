"""多模型路由与 failover（M6-c）。

设计要点（逐条对应 08 §5）：
- **只进程内**：不引 LiteLLM/Portkey 等 sidecar（理由见 `api/README.md` 与 08 §5.4 的修订段）；
- **按序候选**：`models.yaml` 的声明顺序即优先级；显式 `model` 优先，其次是主/备顺序；
- **密级 fail-closed**：`clearance_max < 主体密级` 的模型**一律不进候选**；
  显式指定的模型若密级不足 → 403 `clearance_exceeded`，**不回退到别的模型**（不静默降级密级）；
- **只对"上游故障"切换**：连接错误 / 超时 / 5xx 才尝试下一个；4xx 视为请求本身有错，
  **不切换**（换模型只会把同一个错误再犯一次），直接 502 带 `attempts` 上抛；
- **熔断**：连续失败 `threshold`（默认 3）次 → open，冷却 `cooldown_s`（默认 30 s）；
  冷却后 half-open 只放**一次**探测，成功即闭合、失败即重新 open；
- 每次路由都返回 `attempts[]`（含被熔断跳过的那一步），便于审计与排障。

数值口径说明：08 §5.3 早期写的是"连续 5 次失败 / 60 s"，本实现按 T24 任务口径取
**3 次 / 30 s**，两者都可由构造参数或 `models.yaml` 覆盖（见 08 的 2026-11-24 修订段）。
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

import yaml

from .auth import CLEARANCE_RANK
from .errors import ApiError

DEFAULT_MODELS_PATH = Path(__file__).resolve().parent / "models.yaml"

#: 会触发 failover 的上游故障（4xx 不在内：那是请求错，不是模型不可用）
RETRYABLE_UPSTREAM_KINDS = frozenset({"connection", "timeout", "server_error"})

DEFAULT_FAILURE_THRESHOLD = 3
DEFAULT_COOLDOWN_S = 30.0


class UpstreamError(Exception):
    """上游模型调用失败。`kind` 决定是否切换：

    - `connection` / `timeout` / `server_error`：可切换（记熔断失败）；
    - `client_error`：**不切换**（请求本身有错）。
    """

    def __init__(self, kind: str, message: str = "") -> None:
        if kind not in RETRYABLE_UPSTREAM_KINDS | {"client_error"}:
            raise ValueError(f"unknown upstream error kind: {kind!r}")
        self.kind = kind
        super().__init__(message or kind)

    @property
    def retryable(self) -> bool:
        return self.kind in RETRYABLE_UPSTREAM_KINDS


@dataclass(frozen=True)
class ModelEntry:
    id: str
    provider: str = "openai-completions"
    base_url: str = ""
    context_window: int = 0
    max_tokens: int = 0
    clearance_max: str = "internal"
    cost_per_1k_in: float = 0.0
    cost_per_1k_out: float = 0.0
    health: str = "unknown"
    tier: str = "primary"
    timeout_ms: int = 120000
    enabled: bool = True

    def covers(self, subject_clearance: str) -> bool:
        """该模型能否承载这个主体密级（fail-closed：不认识的值一律 False）。"""
        need = CLEARANCE_RANK.get(str(subject_clearance))
        cap = CLEARANCE_RANK.get(str(self.clearance_max))
        if need is None or cap is None:
            return False
        return cap >= need

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "context_window": self.context_window,
            "max_tokens": self.max_tokens,
            "clearance_max": self.clearance_max,
            "tier": self.tier,
            "timeout_ms": self.timeout_ms,
            "enabled": self.enabled,
            "health": self.health,
        }


class ModelRouter(Protocol):
    def active(self) -> ModelEntry: ...

    def available(self) -> list[ModelEntry]: ...


# ---------------------------------------------------------------------------
# 熔断
# ---------------------------------------------------------------------------
@dataclass
class _BreakerState:
    failures: int = 0
    opened_at: float | None = None
    probe_pending: bool = False

    def as_dict(self, now: float, cooldown_s: float, threshold: int) -> dict[str, Any]:
        if self.opened_at is None:
            state = "closed"
        elif self.probe_pending:
            state = "half_open"
        elif now - self.opened_at >= cooldown_s:
            state = "half_open_ready"
        else:
            state = "open"
        return {
            "state": state,
            "failures": self.failures,
            "opened_at": self.opened_at,
            "cooldown_s": cooldown_s,
            "failure_threshold": threshold,
        }


class CircuitBreaker:
    """每模型一个熔断器：closed → open → half-open(单次探测) → closed/open。"""

    def __init__(
        self,
        *,
        threshold: int = DEFAULT_FAILURE_THRESHOLD,
        cooldown_s: float = DEFAULT_COOLDOWN_S,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if threshold <= 0:
            raise ValueError("threshold must be > 0")
        if cooldown_s < 0:
            raise ValueError("cooldown_s must be >= 0")
        self.threshold = int(threshold)
        self.cooldown_s = float(cooldown_s)
        self._clock = clock or time.monotonic
        self._states: dict[str, _BreakerState] = {}

    def _state(self, model_id: str) -> _BreakerState:
        return self._states.setdefault(model_id, _BreakerState())

    def allow(self, model_id: str) -> bool:
        st = self._state(model_id)
        now = self._clock()
        if st.opened_at is None:
            return True
        if st.probe_pending:
            return False  # 已有一次探测在飞：其余请求直接跳过
        if now - st.opened_at >= self.cooldown_s:
            st.probe_pending = True  # 冷却已过：放一次 half-open 探测
            return True
        return False

    def record_success(self, model_id: str) -> None:
        self._states[model_id] = _BreakerState()

    def record_failure(self, model_id: str) -> None:
        st = self._state(model_id)
        now = self._clock()
        if st.probe_pending or st.opened_at is not None:
            # half-open 探测失败，或 open 期间（理论不该有调用）→ 重新开
            st.opened_at = now
            st.probe_pending = False
            st.failures = max(st.failures, self.threshold)
            return
        st.failures += 1
        if st.failures >= self.threshold:
            st.opened_at = now

    def state(self, model_id: str) -> dict[str, Any]:
        return self._state(model_id).as_dict(self._clock(), self.cooldown_s, self.threshold)

    def snapshot(self, model_ids: list[str]) -> dict[str, dict[str, Any]]:
        return {mid: self.state(mid) for mid in model_ids}


# ---------------------------------------------------------------------------
# 路由结果
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class RouteAttempt:
    model: str
    status: str  # ok | failed | skipped_circuit_open
    error_kind: str | None = None
    latency_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "status": self.status,
            "error_kind": self.error_kind,
            "latency_ms": self.latency_ms,
        }


@dataclass(frozen=True)
class RouteResult:
    model: ModelEntry
    output: Any = None
    attempts: list[RouteAttempt] = field(default_factory=list)

    @property
    def served_by(self) -> str:
        return self.model.id

    def to_dict(self) -> dict[str, Any]:
        return {
            "served_by": self.served_by,
            "attempts": [a.to_dict() for a in self.attempts],
        }


# ---------------------------------------------------------------------------
# 路由实现
# ---------------------------------------------------------------------------
class SingleModelRouter:
    """单模型（向后兼容；M6-a 的 API 形状不变）。"""

    mode = "single"

    def __init__(self, entries: list[ModelEntry], *, default_index: int = 0) -> None:
        if not entries:
            raise ValueError("models.yaml must declare at least one model")
        self._entries = entries
        self._default = default_index
        self.config_fingerprint = _entries_fingerprint(entries)

    @classmethod
    def from_path(cls, path: str | Path | None = None) -> "SingleModelRouter":
        """只取第一条启用的模型，保持单模型语义（不会升级成 FailoverRouter）。"""
        full = FailoverRouter.from_path(path)
        return cls([full.available()[0]])

    def active(self) -> ModelEntry:
        return self._entries[self._default]

    def available(self) -> list[ModelEntry]:
        return list(self._entries)

    def eligible(self, subject_clearance: str, requested_model: str | None = None) -> list[ModelEntry]:
        entry = self.available()[0]
        if not entry.covers(subject_clearance):
            raise ApiError(
                "clearance_exceeded",
                "model clearance_max below request clearance",
                {"model": entry.id, "clearance_max": entry.clearance_max, "request": subject_clearance},
            )
        return [entry]

    def run(
        self,
        call: Callable[[ModelEntry], Any],
        subject_clearance: str,
        requested_model: str | None = None,
    ) -> RouteResult:
        entry = self.eligible(subject_clearance, requested_model)[0]
        started = time.monotonic()
        try:
            output = call(entry)
        except UpstreamError as exc:
            raise ApiError(
                "upstream_unavailable",
                f"upstream failed: {exc.kind}",
                {"attempts": [
                    RouteAttempt(entry.id, "failed", exc.kind, _ms_since(started)).to_dict()
                ]},
            ) from exc
        return RouteResult(
            entry, output, [RouteAttempt(entry.id, "ok", None, _ms_since(started))]
        )


class FailoverRouter:
    """按声明顺序在主/备模型间切换；带熔断与密级约束。"""

    mode = "failover"

    def __init__(
        self,
        entries: list[ModelEntry],
        *,
        breaker: CircuitBreaker | None = None,
        config_fingerprint: str | None = None,
    ) -> None:
        enabled = [e for e in entries if e.enabled]
        if not enabled:
            raise ApiError("model_unavailable", "models.yaml has no enabled model")
        self._all = list(entries)
        self._entries = enabled
        self._breaker = breaker or CircuitBreaker()
        self.config_fingerprint = config_fingerprint or _entries_fingerprint(entries)

    # -- 装配 ---------------------------------------------------------
    @classmethod
    def from_path(
        cls,
        path: str | Path | None = None,
        *,
        breaker: CircuitBreaker | None = None,
    ) -> "FailoverRouter":
        p = Path(path) if path else DEFAULT_MODELS_PATH
        if not p.is_file():
            raise ApiError("model_unavailable", f"models config not found: {p}")
        raw_bytes = p.read_bytes()
        raw = yaml.safe_load(raw_bytes.decode("utf-8")) or {}
        models = raw.get("models") if isinstance(raw, Mapping) else None
        if not isinstance(models, list) or not models:
            raise ApiError("model_unavailable", "models.yaml has no models")
        entries: list[ModelEntry] = []
        for item in models:
            if not isinstance(item, Mapping):
                raise ApiError("model_unavailable", "malformed model entry")
            try:
                entries.append(
                    ModelEntry(
                        id=str(item["id"]),
                        provider=str(item.get("provider") or "openai-completions"),
                        base_url=str(item.get("base_url") or ""),
                        context_window=int(item.get("context_window") or 0),
                        max_tokens=int(item.get("max_tokens") or 0),
                        clearance_max=str(
                            item.get("clearance_max") or item.get("max_clearance") or "internal"
                        ),
                        cost_per_1k_in=float(item.get("cost_per_1k_in") or 0.0),
                        cost_per_1k_out=float(item.get("cost_per_1k_out") or 0.0),
                        health=str(item.get("health") or "unknown"),
                        tier=str(item.get("tier") or "primary"),
                        timeout_ms=int(item.get("timeout_ms") or 120000),
                        enabled=bool(item.get("enabled", True)),
                    )
                )
            except (KeyError, TypeError, ValueError) as exc:
                raise ApiError("model_unavailable", f"bad model entry: {exc}") from exc
        fp = "sha256:" + hashlib.sha256(raw_bytes).hexdigest()
        return cls(entries, breaker=breaker, config_fingerprint=fp)

    # -- ModelRouter 协议 ---------------------------------------------
    def available(self) -> list[ModelEntry]:
        return list(self._entries)

    def active(self) -> ModelEntry:
        """优先返回第一个未被熔断打开的模型；全开则返回第一个（信息用途）。"""
        for entry in self._entries:
            if self._breaker.state(entry.id)["state"] in ("closed", "half_open_ready"):
                return entry
        return self._entries[0]

    def breaker_state(self) -> dict[str, dict[str, Any]]:
        return self._breaker.snapshot([e.id for e in self._all])

    # -- 选择与执行 ---------------------------------------------------
    def eligible(
        self, subject_clearance: str, requested_model: str | None = None
    ) -> list[ModelEntry]:
        """返回候选（已按密级过滤、保持优先级）。显式模型不合规时 fail-closed。"""
        if requested_model:
            match = next((e for e in self._entries if e.id == requested_model), None)
            if match is None:
                known = [e.id for e in self._entries]
                # 被 enabled:false 关掉的模型也算"存在但不可用"
                if any(e.id == requested_model for e in self._all):
                    raise ApiError(
                        "model_unavailable",
                        "requested model is disabled",
                        {"model": requested_model},
                    )
                raise ApiError(
                    "invalid_request",
                    "unknown model",
                    {"model": requested_model, "known": known},
                )
            if not match.covers(subject_clearance):
                raise ApiError(
                    "clearance_exceeded",
                    "requested model clearance_max below request clearance",
                    {
                        "model": match.id,
                        "clearance_max": match.clearance_max,
                        "request": subject_clearance,
                    },
                )
            return [match]
        candidates = [e for e in self._entries if e.covers(subject_clearance)]
        return candidates

    def run(
        self,
        call: Callable[[ModelEntry], Any],
        subject_clearance: str,
        requested_model: str | None = None,
    ) -> RouteResult:
        candidates = self.eligible(subject_clearance, requested_model)
        if not candidates:
            raise ApiError(
                "model_unavailable",
                "no model satisfies the request clearance",
                {"reason": "no_eligible_model", "clearance": subject_clearance},
            )
        attempts: list[RouteAttempt] = []
        for entry in candidates:
            if not self._breaker.allow(entry.id):
                attempts.append(RouteAttempt(entry.id, "skipped_circuit_open"))
                continue
            started = time.monotonic()
            try:
                output = call(entry)
            except UpstreamError as exc:
                latency = _ms_since(started)
                attempts.append(RouteAttempt(entry.id, "failed", exc.kind, latency))
                if exc.retryable:
                    self._breaker.record_failure(entry.id)
                    continue
                # 4xx：请求本身有错，换模型无意义
                raise ApiError(
                    "upstream_unavailable",
                    f"upstream rejected the request: {exc}",
                    {"attempts": [a.to_dict() for a in attempts], "failover": False},
                ) from exc
            except Exception as exc:  # noqa: BLE001 - 未知异常按上游故障处理并切换
                self._breaker.record_failure(entry.id)
                attempts.append(
                    RouteAttempt(entry.id, "failed", "server_error", _ms_since(started))
                )
                continue
            self._breaker.record_success(entry.id)
            attempts.append(RouteAttempt(entry.id, "ok", None, _ms_since(started)))
            return RouteResult(entry, output, attempts)

        failed = [a for a in attempts if a.status == "failed"]
        skipped = [a for a in attempts if a.status == "skipped_circuit_open"]
        if failed:
            raise ApiError(
                "upstream_unavailable",
                "all candidate models failed",
                {"attempts": [a.to_dict() for a in attempts]},
            )
        raise ApiError(
            "model_unavailable",
            "all candidate models are circuit-open",
            {
                "reason": "all_circuit_open",
                "attempts": [a.to_dict() for a in attempts],
                "skipped": len(skipped),
            },
        )


def _entries_fingerprint(entries: list[ModelEntry]) -> str:
    raw = "\n".join(
        f"{e.id}|{e.provider}|{e.base_url}|{e.clearance_max}|{e.tier}|{int(e.enabled)}"
        for e in entries
    )
    return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _ms_since(started: float) -> int:
    return int((time.monotonic() - started) * 1000)
