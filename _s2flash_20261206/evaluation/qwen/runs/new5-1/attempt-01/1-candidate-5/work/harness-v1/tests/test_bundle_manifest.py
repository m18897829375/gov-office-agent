# -*- coding: utf-8 -*-
"""离线包完整性防漂移测试（T35）。

背景：T34 新增 `authz/` 后 `build_bundle.py` 的 INCLUDE_DIRS 未同步，
导致打出来的包 `import api.app` 直接 `ModuleNotFoundError: authz`。
本文件用**静态检查 + 产物检查**把这个坑封死：

1. 运行期目录集合必须全部在 INCLUDE_DIRS 里；
2. 我们自己的包凡被 `api/`、`deploy/` 顶层导入，必须都在 INCLUDE_DIRS 里；
3. build_bundle.verify_tree 能识别缺失/空目录、缺关键文件、以及"不该进包"的目录；
4. 当前 bundle 的每个运行期目录存在且非空（未构建时跳过）；
5. 三套 checksums 逐条哈希可校验（未构建时跳过）；
6. deploy/ 必须进 tree（systemd 的 ExecStart 依赖它）；
7. 平台隔离：Windows wheels 无 manylinux、Linux wheels 无 win_amd64；
8. WP13-B2b2：`dsh/`、`mcp/` 入包（`dsh/dsh-home` 运行期状态**不**入包），mcp SDK 版本 pin。
"""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import os
import re
from pathlib import Path

import pytest

HV = Path(__file__).resolve().parents[1]
REPO = HV.parent
BUILD_PY = HV / "deploy" / "bundle" / "build_bundle.py"
BUNDLE = Path(os.environ.get("GOV_TEST_BUNDLE_ROOT") or BUILD_PY.parent)
REQUIREMENTS_IN = HV / "deploy" / "requirements-bundle.in"

# 标准库 + 第三方白名单：静态扫描时视为"外部包"，不要求进 INCLUDE_DIRS。
STDLIB = {
    "__future__", "argparse", "ast", "asyncio", "base64", "collections",
    "contextlib", "csv", "dataclasses", "datetime", "decimal", "difflib", "enum",
    "filecmp", "functools", "glob", "hashlib", "hmac", "html", "http", "importlib",
    "inspect", "io", "ipaddress", "itertools", "json", "logging", "math", "os",
    "pathlib", "platform", "queue", "random", "re", "secrets", "shutil", "signal",
    "socket", "sqlite3", "ssl", "statistics", "string", "struct", "subprocess",
    "sys", "tempfile", "textwrap", "threading", "time", "traceback", "types",
    "typing", "unicodedata", "unittest", "urllib", "uuid", "warnings", "weakref",
    "zipfile",
}
THIRD_PARTY = {
    "fastapi", "starlette", "uvicorn", "pydantic", "httpx", "yaml",
    "jsonschema", "sqlalchemy", "pytest", "anyio", "sniffio", "mcp",
}

# 必须进包的运行期目录（与 build_bundle.RUNTIME_DIRS 互补的硬要求）。
REQUIRED_RUNTIME = {
    "src", "api", "authz", "context", "eval", "obs",
    "training", "policy", "plugins", "scripts", "tests", "supply",
    "dsh", "mcp",
    # WP13-B2b2 装后自检暴露的既有缺口：api / mcp / scripts 直接 import 或按路径读
    "review", "scenarios", "web",
}


def _load_build_module():
    assert BUILD_PY.is_file(), f"missing {BUILD_PY}"
    spec = importlib.util.spec_from_file_location("build_bundle_under_test", BUILD_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


# 构建工具本身不进安装包（deploy/bundle/ 是构建机资产）：
# 装好的机器上这些"构建期检查"应跳过，而不是失败。
requires_build_tool = pytest.mark.skipif(
    not BUILD_PY.is_file(),
    reason="离线包不含 deploy/bundle/build_bundle.py（构建期检查）",
)


@requires_build_tool
def test_runtime_dirs_cover_required_set() -> None:
    mod = _load_build_module()
    include = set(mod.INCLUDE_DIRS)
    runtime = set(mod.RUNTIME_DIRS)
    assert REQUIRED_RUNTIME <= runtime, f"RUNTIME_DIRS 缺: {REQUIRED_RUNTIME - runtime}"
    assert REQUIRED_RUNTIME <= include, f"INCLUDE_DIRS 缺: {REQUIRED_RUNTIME - include}"
    assert "authz" in include, "authz 必须进包（api.app 直接 import）"


@requires_build_tool
def test_own_imports_are_packaged() -> None:
    """api/、deploy/、scripts/、mcp/ 顶层导入的自有包必须都在 INCLUDE_DIRS。

    WP13-B2b2：把 `api/scenarios.py`、`scripts/web_server.py`、`mcp/business_server.py`
    也纳入扫描——这三个是产品入口，它们 import 的 `review` / `scenarios` 曾被漏在包外
    （装后 `import api.app` → `ModuleNotFoundError: review`）。
    """
    mod = _load_build_module()
    include = set(mod.INCLUDE_DIRS)
    targets = [
        HV / "api" / "app.py",
        HV / "api" / "auth.py",
        HV / "api" / "scenarios.py",
        HV / "deploy" / "serve_api.py",
        HV / "scripts" / "web_server.py",
        HV / "mcp" / "business_server.py",
    ]
    missing: list[str] = []
    for path in targets:
        assert path.is_file(), f"missing {path}"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module.split(".")[0]]
            for name in names:
                if name in STDLIB or name in THIRD_PARTY:
                    continue
                # 我们自己的包：要么在 INCLUDE_DIRS，要么是 gov_harness（src）
                if name == "gov_harness":
                    ok = "src" in include
                else:
                    ok = name in include
                if not ok:
                    missing.append(f"{path.name}: import {name}")
    assert not missing, "自有包未进包: " + "; ".join(sorted(set(missing)))


@requires_build_tool
def test_verify_tree_detects_missing_and_empty(tmp_path: Path) -> None:
    mod = _load_build_module()
    # 1) 空树 → 每个运行期目录都缺 + 每个必须文件都缺（禁用目录不存在，不报）
    missing = mod.verify_tree(tmp_path)
    assert len(missing) == len(mod.RUNTIME_DIRS) + len(mod.REQUIRED_TREE_FILES)
    # 2) 建全（目录 + 必须文件）→ 通过
    for d in mod.RUNTIME_DIRS:
        p = tmp_path / d
        p.mkdir(parents=True)
        (p / "x.py").write_text("x = 1\n", encoding="utf-8")
    for rel in mod.REQUIRED_TREE_FILES:
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x = 1\n", encoding="utf-8")
    assert mod.verify_tree(tmp_path) == []
    # 3) 目录空 → 报
    (tmp_path / "authz" / "x.py").unlink()
    missing = mod.verify_tree(tmp_path)
    assert any(m.startswith("authz/") for m in missing), missing
    # 4) 目录非空但**关键文件**缺 → 也要报（目录非空 ≠ 该有的文件在）
    (tmp_path / "dsh" / "setup_home.py").unlink()
    missing = mod.verify_tree(tmp_path)
    assert any("dsh/setup_home.py" in m for m in missing), missing
    # 5) 运行期状态目录（dsh/dsh-home）出现 → 必须报"不许进包"
    (tmp_path / "dsh" / "dsh-home" / "sessions").mkdir(parents=True)
    missing = mod.verify_tree(tmp_path)
    assert any("dsh/dsh-home" in m for m in missing), missing


@pytest.mark.skipif(not (BUNDLE / "tree" / "harness-v1").is_dir(), reason="bundle 未构建")
def test_bundle_tree_has_all_runtime_dirs() -> None:
    mod = _load_build_module()
    hv = BUNDLE / "tree" / "harness-v1"
    missing = mod.verify_tree(hv)
    assert missing == [], f"bundle tree 缺运行期目录/关键文件: {missing}"
    # deploy 入口必须在 tree 里（systemd ExecStart 指向它），且 gov-web 单元也在
    assert (hv / "deploy" / "serve_api.py").is_file()
    units = {p.name for p in (hv / "deploy" / "systemd").glob("*.service")}
    assert units, "systemd 单元缺失"
    assert "gov-web.service" in units, f"gov-web.service 未进包: {sorted(units)}"
    # WP13-B2b2：DSH 接线与业务 MCP server 在包里，运行期状态（dsh-home）**不在**
    assert (hv / "dsh" / "setup_home.py").is_file()
    assert (hv / "dsh" / "profile" / "cordis.patch.yml").is_file()
    assert (hv / "mcp" / "business_server.py").is_file()
    assert not (hv / "dsh" / "dsh-home").exists(), "dsh/dsh-home（运行期状态）不许进包"


@pytest.mark.skipif(not REQUIREMENTS_IN.is_file(), reason="deploy/requirements-bundle.in 缺失")
def test_mcp_sdk_is_pinned_and_bundle_requirements_match() -> None:
    """业务 MCP server 的 SDK 必须 pin 在依赖清单里（否则装出来的包起不来 MCP server）。"""
    text = REQUIREMENTS_IN.read_text(encoding="utf-8")
    assert re.search(r"^mcp==1\.27\.0$", text, re.M), "requirements-bundle.in 缺 mcp==1.27.0"
    server = HV / "mcp" / "business_server.py"
    assert server.is_file(), f"missing {server}"
    assert re.search(r"^from mcp import|^import mcp|^from mcp\.", server.read_text(encoding="utf-8"), re.M), (
        "mcp/business_server.py 没有 import mcp；pin 与实现需同步复核"
    )
    generated = BUNDLE / "requirements.txt"
    if generated.is_file():
        assert generated.read_text(encoding="utf-8") == text, (
            "bundle/requirements.txt 与 requirements-bundle.in 不一致（重新构建 bundle）"
        )


@pytest.mark.skipif(not (BUNDLE / "checksums.txt").is_file(), reason="bundle 未构建")
def test_checksums_all_profiles_verify() -> None:
    names = ["checksums.txt", "checksums-linux-cp311.txt", "checksums-linux-cp312.txt"]
    checked: dict[str, int] = {}
    for name in names:
        p = BUNDLE / name
        assert p.is_file(), f"missing {p}"
        ok = 0
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            digest, _, rel = line.partition("  ")
            rel = rel.strip().lstrip("*")
            f = BUNDLE.joinpath(*rel.split("/"))
            assert f.is_file(), f"{name}: missing {rel}"
            got = hashlib.sha256(f.read_bytes()).hexdigest()
            assert got == digest, f"{name}: hash mismatch {rel}"
            ok += 1
        assert ok > 100, f"{name}: 条目过少 ({ok})"
        checked[name] = ok
        # WP13-B2b2：DSH 接线 / 业务 MCP server / mcp SDK wheel 必须在包内；
        # 而运行期状态（dsh-home）**不许**在包内。
        text = p.read_text(encoding="utf-8")
        assert "tree/harness-v1/dsh/setup_home.py" in text, f"{name}: dsh/ 未入包"
        assert "tree/harness-v1/dsh/profile/cordis.patch.yml" in text, f"{name}: profile 模板未入包"
        assert "tree/harness-v1/mcp/business_server.py" in text, f"{name}: mcp/ 未入包"
        assert "mcp-1.27.0" in text, f"{name}: mcp SDK wheel 不在包内"
        assert "tree/harness-v1/dsh/dsh-home" not in text, f"{name}: dsh-home 不许入包"
    assert checked["checksums-linux-cp312.txt"] >= checked["checksums.txt"] - 5


@pytest.mark.skipif(not (BUNDLE / "wheels-linux-cp312").is_dir(), reason="bundle 未构建")
def test_platform_wheels_are_isolated() -> None:
    files = list(BUNDLE.rglob("*.whl"))
    win = [f.name for f in files if f.parent.name == "wheels"]
    linux = [f.name for f in files if f.parent.name.startswith("wheels-linux")]
    assert win, "缺少 Windows wheels"
    assert linux, "缺少 Linux wheels"
    assert not any("manylinux" in n for n in win), "Windows wheels 里混入 manylinux"
    assert not any("win_amd64" in n for n in linux), "Linux wheels 里混入 win_amd64"


@pytest.mark.skipif(
    not ((HV / 'deploy' / 'install.sh').is_file() and (HV / 'deploy' / 'install.ps1').is_file()),
    reason='离线包不含安装脚本（构建期检查）',
)
def test_installers_add_path_hook_and_docs() -> None:
    """安装器必须写 gov-harness.pth、部署 DSH home，README 必须写运行期目录。"""
    sh = (HV / "deploy" / "install.sh").read_text(encoding="utf-8")
    ps = (HV / "deploy" / "install.ps1").read_text(encoding="utf-8")
    assert "gov-harness.pth" in sh, "install.sh 缺少 .pth 路径钩子"
    assert "gov-harness.pth" in ps, "install.ps1 缺少 .pth 路径钩子"
    # WP13-B2b2：装完必须把 DSH 隔离 home 部署出来（profile/插件/派生策略），否则 DSH 起不来
    assert "setup_home.py" in sh, "install.sh 未部署 DSH home（dsh/setup_home.py）"
    assert "setup_home.py" in ps, "install.ps1 未部署 DSH home（dsh/setup_home.py）"
    assert "GOV_DSH_REPO" in sh and "GOV_DSH_REPO" in ps, "安装器未注入 GOV_DSH_REPO"
    readme = (HV / "deploy" / "README.md").read_text(encoding="utf-8")
    assert "运行期目录清单与防漂移" in readme
    for d in ("authz", "supply", "obs", "dsh", "mcp"):
        assert d in readme, f"README 运行期清单缺 {d}"
