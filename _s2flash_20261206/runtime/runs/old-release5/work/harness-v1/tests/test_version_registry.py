"""`tools/version_registry.py`：指纹采集、changelog、--check/--bump 漂移检测。"""

from __future__ import annotations

import json
from pathlib import Path

from tools import version_registry as vr

REPO = Path(__file__).resolve().parents[1]


def test_collect_covers_required_components() -> None:
    current = vr.collect(REPO)
    required = {
        "policy.policy_yaml",
        "policy.tools_yaml",
        "policy.rules_json",
        "prompt.S1",
        "prompt.S2",
        "prompt.S3",
        "prompt.module",
        "profile.dsh_template",
        "profile.dsh_home_biz",
        "tool.adapter.gov_doc_stub",
    }
    assert required.issubset(current)
    for cid, row in current.items():
        assert row["id"] == cid
        assert row["exists"] is True, f"{cid} missing: {row['path']}"
        assert row["digest"].startswith("sha256:") and len(row["digest"]) == 71
        assert row["path"] and not Path(row["path"]).is_absolute()
    assert current["prompt.S1"]["meta"]["prompt_version"].startswith("S1-policy-qa.v0")
    assert current["prompt.S2"]["meta"]["prompt_version"].startswith("S2-doc-draft.body.v0")


def test_bump_then_check_reports_no_drift(tmp_path: Path) -> None:
    current = vr.collect(REPO)
    registry = vr.build_registry(current, None, note="test init", now="2026-11-30T00:00:00+00:00")
    assert registry["schema_version"] == vr.SCHEMA_VERSION
    assert registry["revision"] == 1
    assert vr.check_registry(current, registry) == []

    path = vr.write_registry(tmp_path / "versions.json", registry)
    loaded = vr.load_registry(path)
    assert loaded is not None
    assert loaded["components"]["policy.policy_yaml"]["version"] == "1"
    assert loaded["components"]["policy.policy_yaml"]["changelog"][0]["note"] == "test init"
    assert len(loaded["changelog"]) == 1


def test_check_detects_digest_change_and_missing_file() -> None:
    current = vr.collect(REPO)
    registry = vr.build_registry(current, None, now="2026-11-30T00:00:00+00:00")
    tampered = json.loads(json.dumps(current))
    tampered["policy.policy_yaml"]["digest"] = "sha256:" + "0" * 64
    tampered["prompt.S1"]["digest"] = None
    tampered["prompt.S1"]["exists"] = False

    drifts = {d.id: d for d in vr.check_registry(tampered, registry)}
    assert drifts["policy.policy_yaml"].reason == "digest_changed"
    assert drifts["prompt.S1"].reason == "file_missing"
    assert "policy.tools_yaml" not in drifts


def test_check_detects_unregistered_component() -> None:
    current = vr.collect(REPO)
    registry = vr.build_registry(current, None, now="2026-11-30T00:00:00+00:00")
    registry["components"].pop("prompt.S3")
    drifts = {d.id: d for d in vr.check_registry(current, registry)}
    assert drifts["prompt.S3"].reason == "not_registered"


def test_bump_appends_changelog_and_increments_version() -> None:
    current = vr.collect(REPO)
    first = vr.build_registry(current, None, note="init", now="2026-11-30T00:00:00+00:00")
    changed = json.loads(json.dumps(current))
    changed["policy.policy_yaml"]["digest"] = "sha256:" + "a" * 64
    second = vr.build_registry(changed, first, note="tighten rule", now="2026-11-30T01:00:00+00:00")

    entry = second["components"]["policy.policy_yaml"]
    assert entry["version"] == "2"
    assert [row["version"] for row in entry["changelog"]] == ["1", "2"]
    assert entry["changelog"][-1]["note"] == "tighten rule"
    assert second["revision"] == 2
    assert second["changelog"][-1]["changed"] == ["policy.policy_yaml"]
    # 未变更组件不涨版本
    assert second["components"]["policy.tools_yaml"]["version"] == "1"
    # 新快照自检无漂移
    assert vr.check_registry(changed, second) == []


def test_missing_registry_is_drift() -> None:
    current = vr.collect(REPO)
    drifts = vr.check_registry(current, None)
    assert len(drifts) == 1 and drifts[0].reason == "registry_missing"


def test_cli_bump_then_check_roundtrip(tmp_path: Path, capsys) -> None:
    registry = tmp_path / "versions.json"
    assert vr.main(["--bump", "--root", str(REPO), "--registry", str(registry), "--note", "cli"]) == 0
    out = capsys.readouterr().out
    assert "bumped" in out
    assert registry.is_file()

    assert vr.main(["--check", "--root", str(REPO), "--registry", str(registry)]) == 0
    out = capsys.readouterr().out
    assert "PASS: no drift" in out

    assert vr.main(["--check", "--root", str(REPO), "--registry", str(registry), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True
    assert payload["drifts"] == []
