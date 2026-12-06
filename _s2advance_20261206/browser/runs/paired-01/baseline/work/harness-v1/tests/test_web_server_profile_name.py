# -*- coding: utf-8 -*-
"""WP13-B2b2：`GOV_DSH_PROFILE`（供应链闸门的 patch 文件路径）与 profile **名**拆开。

背景：`deploy/serve_api.py` 与 `supply.startup_guard` 用 `GOV_DSH_PROFILE` 表示
**patch 文件路径**；`scripts/web_server.py` 曾把同一个变量当 **profile 名**读，
于是 `GOV_DSH_PROFILE=/etc/gov/profiles/m2-closed/cordis.patch.yml` 会让 DSH 收到
一个"叫路径的 profile"（`profile ... does not exist`）。

本文件把拆名钉死：
1. 只有 `GOV_DSH_PROFILE_NAME` 能改默认 profile 名；
2. `GOV_DSH_PROFILE` 给**路径**时，默认 profile 仍是 `biz`（路径不会被当名字）；
3. `scripts/web_server.py` 源码里不再有 `os.environ.get("GOV_DSH_PROFILE")`。
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
SUPPLY_GATE_PROFILE_PATH = "/etc/gov/profiles/m2-closed/cordis.patch.yml"


def _load_web_server(monkeypatch, name: str = "web_server_profile_under_test"):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / "web_server.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_profile_is_biz(monkeypatch) -> None:
    monkeypatch.delenv("GOV_DSH_PROFILE_NAME", raising=False)
    monkeypatch.delenv("GOV_DSH_PROFILE", raising=False)
    module = _load_web_server(monkeypatch, "web_server_profile_default")
    assert module.DEFAULT_DSH_PROFILE == "biz"
    assert module.ENGINE_CHOICES == ("dsh", "fixture", "real")
    assert module.DEFAULT_ENGINE == "dsh"


def test_supply_gate_path_never_becomes_profile_name(monkeypatch) -> None:
    """供应链闸门的 `GOV_DSH_PROFILE=<patch 路径>` 不能被当 profile 名。"""
    monkeypatch.delenv("GOV_DSH_PROFILE_NAME", raising=False)
    monkeypatch.setenv("GOV_DSH_PROFILE", SUPPLY_GATE_PROFILE_PATH)
    module = _load_web_server(monkeypatch, "web_server_profile_path_value")
    assert module.DEFAULT_DSH_PROFILE == "biz"


def test_profile_name_env_wins(monkeypatch) -> None:
    monkeypatch.setenv("GOV_DSH_PROFILE_NAME", "biz-2")
    monkeypatch.setenv("GOV_DSH_PROFILE", SUPPLY_GATE_PROFILE_PATH)
    module = _load_web_server(monkeypatch, "web_server_profile_name_env")
    assert module.DEFAULT_DSH_PROFILE == "biz-2"


def test_empty_profile_name_falls_back_to_biz(monkeypatch) -> None:
    monkeypatch.setenv("GOV_DSH_PROFILE_NAME", "")
    module = _load_web_server(monkeypatch, "web_server_profile_empty")
    assert module.DEFAULT_DSH_PROFILE == "biz"


def test_web_server_does_not_read_supply_gate_variable() -> None:
    """源码级：web_server.py 不许读 `GOV_DSH_PROFILE`（只许读 `GOV_DSH_PROFILE_NAME`）。"""
    source = (SCRIPTS / "web_server.py").read_text(encoding="utf-8")
    assert re.search(r"""os\.environ\.get\(\s*["']GOV_DSH_PROFILE["']""", source) is None, (
        "scripts/web_server.py 又去读 GOV_DSH_PROFILE 了（那是供应链闸门的 patch 路径）"
    )
    assert "GOV_DSH_PROFILE_NAME" in source


def test_supply_gate_keeps_path_semantics() -> None:
    """`deploy/serve_api.py` 保留 `GOV_DSH_PROFILE` 的**路径**语义（拆名不动它）。"""
    source = (ROOT / "deploy" / "serve_api.py").read_text(encoding="utf-8")
    assert re.search(r"""os\.environ\.get\(\s*["']GOV_DSH_PROFILE["']""", source) is not None


@pytest.mark.skipif(
    not (ROOT / "deploy" / "gov.env.example").is_file(), reason="gov.env.example 缺失"
)
def test_env_example_documents_both_names() -> None:
    text = (ROOT / "deploy" / "gov.env.example").read_text(encoding="utf-8")
    assert re.search(r"^GOV_DSH_PROFILE_NAME=biz$", text, re.M), "gov.env.example 缺 GOV_DSH_PROFILE_NAME=biz"
    assert re.search(r"^GOV_DSH_PROFILE=", text, re.M), "gov.env.example 仍要给供应链闸门 GOV_DSH_PROFILE"
