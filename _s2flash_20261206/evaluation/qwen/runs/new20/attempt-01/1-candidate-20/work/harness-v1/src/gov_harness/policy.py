"""策略引擎（E/F 子系统的 PDP 端口）。

M1 只实现内置参考引擎（YAML 规则求值 + 默认拒绝）。
`PolicyEngine` 是端口：E 子系统的对比实验（T-07）结束前不锁定 OPA/Casbin，
未来新增 `OpaPolicyEngine(PolicyEngine)` 即可替换，网关代码不动。
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from .models import (
    Autonomy,
    Clearance,
    Decision,
    SideEffect,
    Subject,
    ToolSpec,
    Verdict,
    content_digest,
)

VALID_VERDICTS = {v.value for v in Verdict}
_ALLOWED_RULE_KEYS = {
    "name",
    "tool",
    "roles",
    "tenants",
    "side_effect",
    "clearances",
    "verdict",
    "required_role",
    "reason",
}


class PolicyError(ValueError):
    """策略文件缺失、格式错误或不合法。"""


@dataclass(frozen=True)
class Rule:
    name: str
    tool: str
    verdict: Verdict
    roles: frozenset[str] | None = None
    tenants: frozenset[str] | None = None
    side_effects: frozenset[SideEffect] | None = None
    clearances: frozenset[Clearance] | None = None
    required_role: str | None = None
    reason: str | None = None

    def matches(self, subject: Subject, spec: ToolSpec) -> bool:
        if not fnmatch.fnmatchcase(spec.name, self.tool):
            return False
        if self.roles is not None and not (self.roles & set(subject.roles)):
            return False
        if self.tenants is not None and subject.tenant_id not in self.tenants:
            return False
        if self.side_effects is not None and spec.side_effect not in self.side_effects:
            return False
        if self.clearances is not None and subject.clearance not in self.clearances:
            return False
        return True


def _as_list(value: Any, field: str, rule_name: str) -> list[Any] | None:
    if value is None:
        return None
    if isinstance(value, (str, bytes)):
        return [value]
    if isinstance(value, Sequence):
        return list(value)
    raise PolicyError(f"rule {rule_name!r}: {field} must be a string or list")


class PolicyEngine:
    """PDP 端口。"""

    @property
    def fingerprint(self) -> str:  # pragma: no cover - 接口声明
        raise NotImplementedError

    @property
    def egress_allowlist(self) -> frozenset[str]:  # pragma: no cover - 接口声明
        raise NotImplementedError

    @property
    def autonomy_default(self) -> Autonomy:  # pragma: no cover - 接口声明
        raise NotImplementedError

    def decide(
        self, subject: Subject, spec: ToolSpec, args: Mapping[str, Any]
    ) -> Decision:  # pragma: no cover - 接口声明
        raise NotImplementedError


class YamlPolicyEngine(PolicyEngine):
    """内置参考实现：有序规则首匹配优先，未命中一律默认拒绝。"""

    def __init__(self, document: Mapping[str, Any]) -> None:
        if not isinstance(document, Mapping):
            raise PolicyError("policy document must be a mapping")
        self._document = dict(document)
        self._version = document.get("version")
        self._name = str(document.get("name") or "unnamed")
        self._rules = tuple(self._load_rules(document.get("rules") or []))
        defaults = document.get("defaults") or {}
        if not isinstance(defaults, Mapping):
            raise PolicyError("defaults must be a mapping")
        default_verdict = str(defaults.get("verdict", "deny"))
        if default_verdict not in VALID_VERDICTS:
            raise PolicyError(f"defaults.verdict invalid: {default_verdict!r}")
        self._default_verdict = Verdict(default_verdict)
        self._default_reason = str(defaults.get("reason", "no_matching_rule"))
        egress = document.get("egress") or {}
        if not isinstance(egress, Mapping):
            raise PolicyError("egress must be a mapping")
        allow = egress.get("allowlist") or []
        if not isinstance(allow, (list, tuple)):
            raise PolicyError("egress.allowlist must be a list")
        self._egress = frozenset(str(d) for d in allow)
        autonomy = str(document.get("autonomy_default", Autonomy.APPROVE_WRITES.value))
        try:
            self._autonomy = Autonomy(autonomy)
        except ValueError as exc:
            raise PolicyError(f"autonomy_default invalid: {autonomy!r}") from exc
        self._fingerprint = content_digest(
            {"version": self._version, "name": self._name, "document": self._document}
        )

    # -- 加载 ---------------------------------------------------------
    @classmethod
    def from_path(cls, path: str | Path) -> "YamlPolicyEngine":
        p = Path(path)
        if not p.is_file():
            raise PolicyError(f"policy file not found: {p}")
        try:
            document = yaml.safe_load(p.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:  # pragma: no cover - 依赖 PyYAML 报错文本
            raise PolicyError(f"policy yaml parse error: {exc}") from exc
        if not isinstance(document, Mapping):
            raise PolicyError("policy file must contain a mapping at top level")
        return cls(document)

    def _load_rules(self, raw_rules: Any) -> list[Rule]:
        if not isinstance(raw_rules, (list, tuple)):
            raise PolicyError("rules must be a list")
        out: list[Rule] = []
        seen_names: set[str] = set()
        for i, raw in enumerate(raw_rules):
            if not isinstance(raw, Mapping):
                raise PolicyError(f"rules[{i}] must be a mapping")
            unknown = set(raw) - _ALLOWED_RULE_KEYS
            if unknown:
                raise PolicyError(f"rules[{i}] has unknown keys: {sorted(unknown)}")
            name = str(raw.get("name") or f"rule-{i}")
            # 规则名必须唯一：重名会让后面的同名规则永远不可达，且 matched_rule 无法定位
            if name in seen_names:
                raise PolicyError(
                    f"duplicate rule name: {name!r} (rules[{i}]); 政务策略不允许重名规则"
                )
            seen_names.add(name)
            verdict_raw = str(raw.get("verdict", "deny"))
            if verdict_raw not in VALID_VERDICTS:
                raise PolicyError(f"rule {name!r}: invalid verdict {verdict_raw!r}")
            side_raw = _as_list(raw.get("side_effect"), "side_effect", name)
            if side_raw is not None:
                side_effects = set()
                for item in side_raw:
                    try:
                        side_effects.add(SideEffect(str(item)))
                    except ValueError as exc:
                        raise PolicyError(f"rule {name!r}: invalid side_effect {item!r}") from exc
            else:
                side_effects = None
            clear_raw = _as_list(raw.get("clearances"), "clearances", name)
            if clear_raw is not None:
                clearances = set()
                for item in clear_raw:
                    try:
                        clearances.add(Clearance(str(item)))
                    except ValueError as exc:
                        raise PolicyError(f"rule {name!r}: invalid clearance {item!r}") from exc
            else:
                clearances = None
            roles = _as_list(raw.get("roles"), "roles", name)
            tenants = _as_list(raw.get("tenants"), "tenants", name)
            out.append(
                Rule(
                    name=name,
                    tool=str(raw.get("tool", "*")),
                    verdict=Verdict(verdict_raw),
                    roles=frozenset(str(r) for r in roles) if roles is not None else None,
                    tenants=frozenset(str(t) for t in tenants) if tenants is not None else None,
                    side_effects=frozenset(side_effects) if side_effects is not None else None,
                    clearances=frozenset(clearances) if clearances is not None else None,
                    required_role=str(raw["required_role"]) if raw.get("required_role") else None,
                    reason=str(raw["reason"]) if raw.get("reason") else None,
                )
            )
        return out

    # -- 查询 ---------------------------------------------------------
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
    def rule_names(self) -> tuple[str, ...]:
        return tuple(rule.name for rule in self._rules)

    def decide(self, subject: Subject, spec: ToolSpec, args: Mapping[str, Any]) -> Decision:
        for rule in self._rules:
            if rule.matches(subject, spec):
                return Decision(
                    verdict=rule.verdict,
                    reason=rule.reason or f"rule:{rule.name}",
                    matched_rule=rule.name,
                    policy_fingerprint=self._fingerprint,
                    required_role=rule.required_role,
                )
        return Decision(
            verdict=self._default_verdict,
            reason=self._default_reason,
            matched_rule="default",
            policy_fingerprint=self._fingerprint,
        )


def apply_autonomy(decision: Decision, spec: ToolSpec, autonomy: Autonomy) -> Decision:
    """自治分级对策略结论的收敛（只会更严，不会更松）。"""
    if spec.side_effect is SideEffect.NONE:
        return decision
    if autonomy is Autonomy.READ_ONLY:
        return Decision(
            verdict=Verdict.DENY,
            reason="autonomy:read_only",
            matched_rule=decision.matched_rule,
            policy_fingerprint=decision.policy_fingerprint,
            required_role=decision.required_role,
            autonomy_applied=True,
        )
    if autonomy is Autonomy.APPROVE_WRITES and decision.verdict is Verdict.ALLOW:
        return Decision(
            verdict=Verdict.REQUIRE_APPROVAL,
            reason="autonomy:approve_writes",
            matched_rule=decision.matched_rule,
            policy_fingerprint=decision.policy_fingerprint,
            required_role=decision.required_role or "reviewer",
            autonomy_applied=True,
        )
    return decision
