"""策略引擎测试（E/F 的 M1 参考实现）。"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from gov_harness.cli import POLICY_PATH
from gov_harness.models import (
    Autonomy,
    Clearance,
    NetworkDecl,
    Protocol_,
    SideEffect,
    Subject,
    ToolSpec,
    Verdict,
    content_digest,
)
from gov_harness.policy import PolicyError, YamlPolicyEngine, apply_autonomy

READ_SPEC = ToolSpec(
    name="lab.read_doc",
    version="1.0.0",
    schema={"type": "object"},
    side_effect=SideEffect.NONE,
    idempotency_key=None,
    network=NetworkDecl.no_egress(),
    max_clearance=Clearance.PUBLIC,
    timeout_ms=1000,
    result_budget_chars=100,
    protocol=Protocol_.BUILTIN,
)

WRITE_SPEC = ToolSpec(
    name="lab.write_record",
    version="1.0.0",
    schema={"type": "object"},
    side_effect=SideEffect.WRITE,
    idempotency_key="{task_id}:{args.record_id}",
    network=NetworkDecl.no_egress(),
    max_clearance=Clearance.INTERNAL,
    timeout_ms=1000,
    result_budget_chars=100,
    protocol=Protocol_.BUILTIN,
    verify_spec={"mode": "readback"},
)


def subject(role: str, clearance: Clearance = Clearance.INTERNAL, tenant: str = "default") -> Subject:
    return Subject(user_id=f"{role}-1", tenant_id=tenant, roles=frozenset({role}), clearance=clearance)


@pytest.fixture()
def engine() -> YamlPolicyEngine:
    return YamlPolicyEngine.from_path(POLICY_PATH)


def test_loads_reference_policy(engine: YamlPolicyEngine) -> None:
    assert engine.rule_names[0] == "deny-secret-any"
    assert "approve-write-record" in engine.rule_names
    assert engine.autonomy_default is Autonomy.APPROVE_WRITES
    # 规则名唯一：无重复且红线只出现一次
    assert len(set(engine.rule_names)) == len(engine.rule_names)
    assert engine.rule_names.count("deny-secret-any") == 1


def test_duplicate_rule_name_rejected(tmp_path: Path) -> None:
    path = tmp_path / "dup.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "rules": [
                    {"name": "same-name", "tool": "lab.read_doc", "verdict": "allow"},
                    {"name": "same-name", "tool": "lab.write_record", "verdict": "deny"},
                ]
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    with pytest.raises(PolicyError) as excinfo:
        YamlPolicyEngine.from_path(path)
    assert "duplicate rule name" in str(excinfo.value)


def test_allow_read_for_clerk(engine: YamlPolicyEngine) -> None:
    decision = engine.decide(subject("clerk", Clearance.PUBLIC), READ_SPEC, {})
    assert decision.verdict is Verdict.ALLOW
    assert decision.matched_rule == "allow-read-doc"


def test_write_requires_approval_for_reviewer(engine: YamlPolicyEngine) -> None:
    decision = engine.decide(subject("reviewer"), WRITE_SPEC, {})
    assert decision.verdict is Verdict.REQUIRE_APPROVAL
    assert decision.required_role == "reviewer"


def test_role_mismatch_falls_back_to_default_deny(engine: YamlPolicyEngine) -> None:
    decision = engine.decide(subject("clerk"), WRITE_SPEC, {})
    assert decision.verdict is Verdict.DENY
    assert decision.matched_rule == "default"
    assert decision.reason == "no_matching_rule"


def test_secret_clearance_denied_even_for_allowed_tool(engine: YamlPolicyEngine) -> None:
    decision = engine.decide(subject("clerk", Clearance.SECRET), READ_SPEC, {})
    assert decision.verdict is Verdict.DENY
    assert decision.matched_rule == "deny-secret-any"
    assert decision.reason == "secret_requires_offline_process"


def test_unknown_tool_denied_by_default(engine: YamlPolicyEngine) -> None:
    other = ToolSpec(
        name="lab.unknown_tool",
        version="1",
        schema={"type": "object"},
        side_effect=SideEffect.NONE,
        idempotency_key=None,
        network=NetworkDecl.no_egress(),
        max_clearance=Clearance.PUBLIC,
        timeout_ms=1000,
        result_budget_chars=10,
        protocol=Protocol_.BUILTIN,
    )
    assert engine.decide(subject("admin", Clearance.SENSITIVE), other, {}).verdict is Verdict.DENY


def test_fingerprint_stable_and_content_addressed(engine: YamlPolicyEngine) -> None:
    again = YamlPolicyEngine.from_path(POLICY_PATH)
    assert engine.fingerprint == again.fingerprint
    assert engine.fingerprint.startswith("sha256:")
    assert engine.fingerprint == content_digest(
        {
            "version": engine._document.get("version"),  # noqa: SLF001 - 测试内部一致性
            "name": engine._document.get("name"),  # noqa: SLF001
            "document": engine._document,  # noqa: SLF001
        }
    )


def test_fingerprint_changes_when_policy_changes(tmp_path: Path) -> None:
    original = yaml.safe_load(POLICY_PATH.read_text(encoding="utf-8"))
    changed = dict(original)
    changed["rules"] = list(original["rules"]) + [
        {"name": "allow-extra", "tool": "lab.extra", "verdict": "allow"}
    ]
    path = tmp_path / "changed.yaml"
    path.write_text(yaml.safe_dump(changed, allow_unicode=True), encoding="utf-8")
    assert YamlPolicyEngine.from_path(path).fingerprint != YamlPolicyEngine.from_path(
        POLICY_PATH
    ).fingerprint


def test_missing_policy_file_raises(tmp_path: Path) -> None:
    with pytest.raises(PolicyError):
        YamlPolicyEngine.from_path(tmp_path / "missing.yaml")


def test_malformed_yaml_raises(tmp_path: Path) -> None:
    path = tmp_path / "bad.yaml"
    path.write_text("rules: [ {name: x\n", encoding="utf-8")
    with pytest.raises(PolicyError):
        YamlPolicyEngine.from_path(path)


def test_unknown_rule_key_rejected(tmp_path: Path) -> None:
    path = tmp_path / "unknown.yaml"
    path.write_text(
        yaml.safe_dump(
            {"rules": [{"name": "x", "tool": "*", "verdict": "allow", "bogus": 1}]},
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    with pytest.raises(PolicyError):
        YamlPolicyEngine.from_path(path)


def test_invalid_verdict_rejected(tmp_path: Path) -> None:
    path = tmp_path / "verdict.yaml"
    path.write_text(
        yaml.safe_dump({"rules": [{"name": "x", "tool": "*", "verdict": "maybe"}]}, allow_unicode=True),
        encoding="utf-8",
    )
    with pytest.raises(PolicyError):
        YamlPolicyEngine.from_path(path)


def test_first_matching_rule_wins(tmp_path: Path) -> None:
    path = tmp_path / "ordered.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "rules": [
                    {"name": "deny-first", "tool": "lab.read_doc", "verdict": "deny"},
                    {"name": "allow-second", "tool": "lab.read_doc", "verdict": "allow"},
                ]
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    engine = YamlPolicyEngine.from_path(path)
    decision = engine.decide(subject("clerk", Clearance.PUBLIC), READ_SPEC, {})
    assert decision.verdict is Verdict.DENY
    assert decision.matched_rule == "deny-first"


def test_tenant_filter(tmp_path: Path) -> None:
    path = tmp_path / "tenant.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "rules": [
                    {
                        "name": "only-office",
                        "tool": "lab.read_doc",
                        "tenants": ["county-office"],
                        "verdict": "allow",
                    }
                ]
            },
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    engine = YamlPolicyEngine.from_path(path)
    assert engine.decide(subject("clerk", Clearance.PUBLIC, "county-office"), READ_SPEC, {}).verdict is Verdict.ALLOW
    assert engine.decide(subject("clerk", Clearance.PUBLIC, "default"), READ_SPEC, {}).verdict is Verdict.DENY


def test_egress_allowlist_exposed(engine: YamlPolicyEngine) -> None:
    assert engine.egress_allowlist == frozenset({"lab.local"})


# ---------------------------------------------------------------- autonomy


def test_autonomy_read_only_denies_writes(engine: YamlPolicyEngine) -> None:
    decision = apply_autonomy(
        engine.decide(subject("reviewer"), WRITE_SPEC, {}), WRITE_SPEC, Autonomy.READ_ONLY
    )
    assert decision.verdict is Verdict.DENY
    assert decision.reason == "autonomy:read_only"
    assert decision.autonomy_applied is True


def test_autonomy_approve_writes_escalates_allow() -> None:
    allow = engine_allow_write()
    decision = apply_autonomy(allow, WRITE_SPEC, Autonomy.APPROVE_WRITES)
    assert decision.verdict is Verdict.REQUIRE_APPROVAL
    assert decision.reason == "autonomy:approve_writes"


def test_autonomy_does_not_touch_read_tools(engine: YamlPolicyEngine) -> None:
    base = engine.decide(subject("clerk", Clearance.PUBLIC), READ_SPEC, {})
    assert apply_autonomy(base, READ_SPEC, Autonomy.READ_ONLY).verdict is Verdict.ALLOW


def test_autonomy_autonomous_keeps_allow() -> None:
    allow = engine_allow_write()
    kept = apply_autonomy(allow, WRITE_SPEC, Autonomy.AUTONOMOUS_WITH_AUDIT)
    assert kept.verdict is Verdict.ALLOW


def engine_allow_write():
    from gov_harness.models import Decision

    return Decision(
        verdict=Verdict.ALLOW,
        reason="rule:allow",
        matched_rule="allow",
        policy_fingerprint="sha256:test",
    )
