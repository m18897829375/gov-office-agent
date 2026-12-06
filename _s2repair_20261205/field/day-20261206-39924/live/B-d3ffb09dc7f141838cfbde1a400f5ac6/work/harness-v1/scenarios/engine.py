"""C5 引擎适配：本地 OpenAI-compatible 真引擎 + 确定性 MockEngine。

- 真引擎默认 `http://127.0.0.1:6017`、模型 `moe-a3b`；只用 stdlib `urllib`，不新增依赖；
- 每次调用追加一行 `requests.jsonl`（完整 prompt/response + 哈希 + usage + latency + 是否 mock）；
- `MockEngine` 读取 `scenarios/e2e/fixtures/*_demo.json` 的 `mock` 字段，供 C5 mock e2e 使用；
  `mock=True` 会进 summary/requests，不允许当成真引擎。
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from gov_harness.models import text_digest

DEFAULT_BASE_URL = "http://127.0.0.1:6017"
DEFAULT_MODEL = "moe-a3b"
SCENARIO_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = SCENARIO_DIR / "e2e" / "fixtures"


class EngineError(RuntimeError):
    """引擎不可达/响应非法/重试耗尽。"""


@dataclass(frozen=True)
class EngineResponse:
    content: str
    model: str
    mock: bool
    request_id: str
    usage: dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0
    raw: dict[str, Any] | None = None


class Engine(Protocol):
    name: str

    def complete(
        self, prompt: str, *, scenario_key: str, stage: str, max_tokens: int = 2048
    ) -> EngineResponse: ...

    def describe(self) -> dict[str, Any]: ...


class RequestLog:
    """线程安全追加 JSONL；不截断、不覆盖。"""

    def __init__(self, path: str | Path | None) -> None:
        self.path = Path(path) if path else None
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._count = 0

    def append(self, record: dict[str, Any]) -> None:
        with self._lock:
            self._count += 1
            if self.path is None:
                return
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")

    @property
    def count(self) -> int:
        return self._count


def engine_health(
    base_url: str = DEFAULT_BASE_URL, timeout: float = 2.0
) -> bool:
    try:
        with urllib.request.urlopen(
            base_url.rstrip("/") + "/health", timeout=timeout
        ) as response:
            return int(response.status) == 200
    except Exception:  # noqa: BLE001 - 健康探针失败
        return False


class OpenAICompatibleEngine:
    """本地 vLLM/OpenAI-compatible `/v1/chat/completions`。"""

    def __init__(
        self,
        *,
        base_url: str = DEFAULT_BASE_URL,
        model: str = DEFAULT_MODEL,
        timeout: float = 600.0,
        retries: int = 2,
        requests_path: str | Path | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.retries = max(0, int(retries))
        self.requests = RequestLog(requests_path)

    @property
    def name(self) -> str:
        return self.model

    def describe(self) -> dict[str, Any]:
        return {
            "kind": "engine",
            "model": self.model,
            "mock": False,
            "base_url": self.base_url,
            "api": f"{self.base_url}/v1/chat/completions",
        }

    def complete(
        self,
        prompt: str,
        *,
        scenario_key: str,
        stage: str,
        max_tokens: int = 2048,
    ) -> EngineResponse:
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
            "max_tokens": int(max_tokens),
        }
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            started = time.monotonic()
            try:
                request = urllib.request.Request(
                    f"{self.base_url}/v1/chat/completions",
                    data=body,
                    headers={"Content-Type": "application/json"},
                )
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    raw_body = response.read().decode("utf-8")
                data = json.loads(raw_body)
                content = str(data["choices"][0]["message"]["content"])
                usage = dict(data.get("usage") or {})
                request_id = str(data.get("id") or f"req-{int(time.time() * 1000)}-{attempt}")
                latency_ms = int((time.monotonic() - started) * 1000)
                self.requests.append(
                    {
                        "ts": _now_iso(),
                        "request_id": request_id,
                        "engine": self.model,
                        "model": self.model,
                        "mock": False,
                        "scenario": scenario_key,
                        "stage": stage,
                        "attempt": attempt,
                        "ok": True,
                        "prompt": prompt,
                        "prompt_sha256": text_digest(prompt),
                        "response": content,
                        "response_sha256": text_digest(content),
                        "usage": usage,
                        "latency_ms": latency_ms,
                    }
                )
                return EngineResponse(
                    content=content,
                    model=self.model,
                    mock=False,
                    request_id=request_id,
                    usage=usage,
                    latency_ms=latency_ms,
                    raw=data,
                )
            except Exception as exc:  # noqa: BLE001 - 记录并重试
                last_error = exc
                latency_ms = int((time.monotonic() - started) * 1000)
                self.requests.append(
                    {
                        "ts": _now_iso(),
                        "request_id": f"req-error-{int(time.time() * 1000)}-{attempt}",
                        "engine": self.model,
                        "model": self.model,
                        "mock": False,
                        "scenario": scenario_key,
                        "stage": stage,
                        "attempt": attempt,
                        "ok": False,
                        "prompt": prompt,
                        "prompt_sha256": text_digest(prompt),
                        "response": "",
                        "response_sha256": None,
                        "usage": {},
                        "latency_ms": latency_ms,
                        "error": f"{type(exc).__name__}: {exc}"[:500],
                    }
                )
                if attempt < self.retries:
                    time.sleep(2.0 * (attempt + 1))
        raise EngineError(
            f"engine call failed after {self.retries + 1} attempts: {last_error!r}"
        )


class MockEngine:
    """确定性 mock：读 C1 合成样例的 `mock` 字段；不调用模型。"""

    def __init__(self, fixtures_dir: str | Path | None = None, requests_path: str | Path | None = None) -> None:
        self.fixtures_dir = Path(fixtures_dir or FIXTURES_DIR)
        self.requests = RequestLog(requests_path)
        self._cache: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._counter = 0

    @property
    def name(self) -> str:
        return "mock"

    def describe(self) -> dict[str, Any]:
        return {
            "kind": "engine",
            "model": "mock",
            "mock": True,
            "note": "MockEngine：只用于 C5 mock e2e/无引擎环境；不代表模型能力。",
        }

    def _fixture(self, scenario_key: str) -> dict[str, Any]:
        key = str(scenario_key).strip().upper()
        if key not in ("S1", "S2", "S3"):
            raise EngineError(f"unknown scenario: {scenario_key!r}")
        if key not in self._cache:
            path = self.fixtures_dir / f"{key.lower()}_demo.json"
            if not path.is_file():
                raise EngineError(f"fixture not found: {path}")
            self._cache[key] = json.loads(path.read_text(encoding="utf-8"))
        return self._cache[key]

    def complete(
        self,
        prompt: str,
        *,
        scenario_key: str,
        stage: str,
        max_tokens: int = 2048,
    ) -> EngineResponse:
        fixture = self._fixture(scenario_key)
        mock = fixture.get("mock") or {}
        if scenario_key == "S1":
            content = str(mock.get("answer") or "")
        elif scenario_key == "S2":
            content = str(mock.get("body") or mock.get("raw") or "")
        elif scenario_key == "S3":
            content = str(mock.get("minutes") or "")
        else:
            raise EngineError(f"unknown scenario: {scenario_key!r}")
        with self._lock:
            self._counter += 1
            request_id = f"mock-{scenario_key}-{stage}-{self._counter}"
        self.requests.append(
            {
                "ts": _now_iso(),
                "request_id": request_id,
                "engine": "mock",
                "model": "mock",
                "mock": True,
                "scenario": scenario_key,
                "stage": stage,
                "attempt": 0,
                "ok": True,
                "prompt": prompt,
                "prompt_sha256": text_digest(prompt),
                "response": content,
                "response_sha256": text_digest(content),
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
                "latency_ms": 0,
            }
        )
        return EngineResponse(
            content=content,
            model="mock",
            mock=True,
            request_id=request_id,
            usage={"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            latency_ms=0,
        )


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now().astimezone().isoformat(timespec="microseconds")


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_MODEL",
    "Engine",
    "EngineError",
    "EngineResponse",
    "FIXTURES_DIR",
    "MockEngine",
    "OpenAICompatibleEngine",
    "RequestLog",
    "engine_health",
]
