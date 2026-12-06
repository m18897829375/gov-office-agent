#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""OPA 策略引擎适配器（`PolicyEngine` 端口的第二个实现）。

定位
----
- **不是默认引擎**：默认仍是内置 `YamlPolicyEngine`；本适配器由
  `build_runtime(pdp="opa")` / 环境变量 `GOV_HARNESS_PDP=opa` 显式开启。
- 策略单一事实源仍是 `policy/policy.yaml`；`policy/opa.rego` 由
  `policy/compile_rego.py` 确定性编译生成（`else` 链复刻"有序首匹配 + 默认拒绝"）。
- **fail-closed**：连接失败、超时、4xx/5xx、空结果、非法 JSON、未知裁决，
  一律返回 `deny` + `matched_rule="opa:fail_closed"`，绝不 fail-open。

指纹
----
`fingerprint` = `sha256:<rego 文件字节>`，与对比实验 E 的口径一致
（`experiments/e-authz` 中 OPA 臂的指纹即 Rego 字节哈希）。
"""

from __future__ import annotations

import hashlib
import json
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from .models import Autonomy, Decision, Subject, ToolSpec, Verdict
from .policy import PolicyError, PolicyEngine

DEFAULT_URL = "http://127.0.0.1:8181"
DEFAULT_TIMEOUT_MS = 300
DECISION_PATH = "/v1/data/gov/decision"
FAIL_CLOSED_RULE = "opa:fail_closed"


class _BadResponse(ValueError):
    """OPA 返回了非法 JSON 或非对象——与网络故障区分，便于 fail-closed 归因。"""


class OPAEngine(PolicyEngine):
    """把裁决委托给本地 OPA server（`opa run --server`）的 PDP。"""

    def __init__(
        self,
        rego: bytes,
        base_url: str = DEFAULT_URL,
        *,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        meta: Mapping[str, Any] | None = None,
    ) -> None:
        if not isinstance(rego, (bytes, bytearray)):
            raise PolicyError("rego must be bytes")
        if int(timeout_ms) <= 0:
            raise PolicyError(f"timeout_ms must be positive, got {timeout_ms!r}")
        self._rego = bytes(rego)
        self._base = str(base_url).rstrip("/")
        self._timeout_ms = int(timeout_ms)
        self._meta = dict(meta or {})
        self._fingerprint = "sha256:" + hashlib.sha256(self._rego).hexdigest()

        allow = self._meta.get("egress_allowlist") or []
        if not isinstance(allow, (list, tuple)):
            raise PolicyError("meta.egress_allowlist must be a list")
        self._egress = frozenset(str(d) for d in allow)

        raw_autonomy = self._meta.get("autonomy_default", Autonomy.APPROVE_WRITES.value)
        try:
            self._autonomy = Autonomy(str(raw_autonomy))
        except ValueError as exc:
            raise PolicyError(f"meta.autonomy_default invalid: {raw_autonomy!r}") from exc

        # 最近一次 fail-closed 的原因，便于诊断与测试断言；不改变裁决。
        self.last_error: str | None = None

    # -- 构造 ---------------------------------------------------------
    @classmethod
    def from_path(
        cls,
        rego_path: str | Path,
        base_url: str = DEFAULT_URL,
        *,
        timeout_ms: int = DEFAULT_TIMEOUT_MS,
        meta_path: str | Path | None = None,
    ) -> "OPAEngine":
        p = Path(rego_path)
        if not p.is_file():
            raise PolicyError(
                f"rego file not found: {p}；先运行 python harness-v1/policy/compile_rego.py"
            )
        mp = Path(meta_path) if meta_path else p.with_suffix(".meta.json")
        meta: Mapping[str, Any] = {}
        if mp.is_file():
            try:
                loaded = json.loads(mp.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                raise PolicyError(f"meta parse error: {mp}: {exc}") from exc
            if not isinstance(loaded, Mapping):
                raise PolicyError(f"meta must be a mapping: {mp}")
            meta = loaded
        return cls(p.read_bytes(), base_url, timeout_ms=timeout_ms, meta=meta)

    # -- 端口 ---------------------------------------------------------
    @property
    def fingerprint(self) -> str:
        return self._fingerprint

    @property
    def egress_allowlist(self) -> frozenset[str]:
        return self._egress

    @property
    def autonomy_default(self) -> Autonomy:
        return self._autonomy

    @property
    def base_url(self) -> str:
        return self._base

    @property
    def rego(self) -> bytes:
        return self._rego

    def decide(self, subject: Subject, spec: ToolSpec, args: Mapping[str, Any]) -> Decision:
        payload = {
            # 只传裁决需要的字段：不把工具参数送往 PDP（参数级策略在网关侧）。
            "input": {
                "subject": {
                    "user_id": subject.user_id,
                    "tenant_id": subject.tenant_id,
                    "roles": sorted(subject.roles),
                    "clearance": subject.clearance.value,
                },
                "tool": {
                    "name": spec.name,
                    "side_effect": spec.side_effect.value,
                    "max_clearance": spec.max_clearance.value,
                },
            }
        }
        try:
            body = self._post(payload)
        except _BadResponse:
            return self._fail_closed("bad_json")
        except urllib.error.HTTPError as exc:
            return self._fail_closed(f"http_{exc.code}")
        except (socket.timeout, TimeoutError):
            return self._fail_closed("timeout")
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            kind = "timeout" if isinstance(reason, (socket.timeout, TimeoutError)) else "connection"
            return self._fail_closed(kind)
        except (OSError, ValueError):
            return self._fail_closed("connection")

        result = body.get("result") if isinstance(body, Mapping) else None
        if not isinstance(result, Mapping) or not result:
            return self._fail_closed("empty_result")

        raw_verdict = result.get("verdict")
        try:
            verdict = Verdict(str(raw_verdict))
        except ValueError:
            return self._fail_closed(f"invalid_verdict:{raw_verdict!r}")

        rule = result.get("rule")
        if not isinstance(rule, str) or not rule:
            return self._fail_closed("missing_rule")
        reason = result.get("reason")
        required_role = result.get("required_role")
        self.last_error = None
        return Decision(
            verdict=verdict,
            reason=str(reason) if reason else f"rule:{rule}",
            matched_rule=rule,
            policy_fingerprint=self._fingerprint,
            required_role=str(required_role) if required_role else None,
        )

    # -- 内部 ---------------------------------------------------------
    def _post(self, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self._base + DECISION_PATH,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=self._timeout_ms / 1000) as response:
            raw = response.read()
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _BadResponse(f"bad json: {exc}") from exc
        if not isinstance(parsed, Mapping):
            raise _BadResponse("response must be a json object")
        return parsed

    def _fail_closed(self, kind: str) -> Decision:
        self.last_error = f"opa_unavailable:{kind}"
        return Decision(
            verdict=Verdict.DENY,
            reason=self.last_error,
            matched_rule=FAIL_CLOSED_RULE,
            policy_fingerprint=self._fingerprint,
        )


__all__ = ["OPAEngine", "FAIL_CLOSED_RULE", "DEFAULT_URL", "DEFAULT_TIMEOUT_MS"]
