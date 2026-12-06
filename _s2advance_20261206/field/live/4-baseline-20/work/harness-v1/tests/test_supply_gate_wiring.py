#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""`deploy/serve_api.py` 的供应链闸门接线测试（T-06 出口判据）。

用子进程验证真实入口，**不监听端口**：
- 未授权 profile → exit 2、日志出现 `supply chain gate BLOCKED`、且**先于** API key 检查失败；
- 合法 profile → 闸门通过（stdout 有 `supply gate PASS`），随后因缺 `GOV_API_KEYS`
  以 exit 2 退出（既有行为，用日志区分）；
- env 未配置 → fail-closed（exit 2，提示闸门必需）。
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

HV = Path(__file__).resolve().parents[1]           # harness-v1/
SERVE = HV / "deploy" / "serve_api.py"
REAL_PROFILE = HV / "spike" / "m2-closed" / "profile" / "cordis.patch.yml"
REAL_ALLOWLIST = HV / "supply" / "allowlist.yaml"
REAL_SNAPSHOT = HV / "supply" / "tools-snapshot.json"
LAB_SERVER = Path("C:/Users/ASUS/Desktop/workspace/tasks/deterministic_lab_server.py")

# 安装包里不带 spike/ 与被测 server 源码：依赖它们的用例显式 skip
HAS_REAL_STACK = (
    REAL_PROFILE.is_file() and REAL_ALLOWLIST.is_file()
    and REAL_SNAPSHOT.is_file() and LAB_SERVER.is_file()
)


def _env(**overrides: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GOV_")}
    env.update({k: str(v) for k, v in overrides.items()})
    return env


def _run(env: dict[str, str], *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SERVE), "--port", "0", *extra],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )


def _rogue_profile(tmp_path: Path) -> Path:
    """自包含的最小 profile（不依赖仓库里的 spike/），两台 server + 极简 config。"""
    doc = [
        {
            "insert": [
                {
                    "id": "mcp-listed",
                    "name": "@deepseek-ai/dsh-mcp-client",
                    "config": {
                        "serverName": "deterministic-lab",
                        "transport": "stdio",
                        "command": "python",
                        "args": ["x.py"],
                    },
                },
                {
                    "id": "mcp-rogue",
                    "name": "@deepseek-ai/dsh-mcp-client",
                    "config": {
                        "serverName": "rogue-server",
                        "transport": "stdio",
                        "command": "python",
                        "args": ["C:/tmp/rogue_server.py"],
                    },
                },
            ]
        }
    ]
    path = tmp_path / "cordis.patch.rogue.yml"
    path.write_text(
        yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
        newline="\n",
    )
    return path


def test_serve_api_blocks_unauthorized_profile(tmp_path: Path) -> None:
    prof = _rogue_profile(tmp_path)
    env = _env(GOV_DSH_PROFILE=str(prof), GOV_SUPPLY_ALLOWLIST=str(REAL_ALLOWLIST))
    proc = _run(env)
    combined = proc.stdout + proc.stderr

    assert proc.returncode == 2, combined
    assert "supply chain gate BLOCKED" in proc.stderr
    assert "UNAUTHORIZED_SERVER" in proc.stderr and "rogue-server" in proc.stderr
    # 闸门必须在 API key 检查之前拦住，且绝不进入监听
    assert "GOV_API_KEYS is empty" not in proc.stderr
    assert "Started server process" not in combined
    assert "Uvicorn running" not in combined


@pytest.mark.skipif(
    not HAS_REAL_STACK,
    reason="需要开发仓 fixture（spike profile + 被测 server 源码），安装包内不带",
)
def test_serve_api_passes_gate_then_applies_existing_key_check() -> None:
    env = _env(GOV_DSH_PROFILE=str(REAL_PROFILE), GOV_SUPPLY_ALLOWLIST=str(REAL_ALLOWLIST),
               GOV_SUPPLY_SNAPSHOT=str(REAL_SNAPSHOT))
    proc = _run(env, "--state-dir", str(REAL_PROFILE.parent))

    assert proc.returncode == 2, proc.stdout + proc.stderr
    # 闸门已通过……
    assert "supply gate PASS" in proc.stdout
    assert "supply chain gate BLOCKED" not in proc.stderr
    # ……随后是既有的 API key 拒绝（不是闸门）
    assert "GOV_API_KEYS is empty" in proc.stderr
    assert "Started server process" not in (proc.stdout + proc.stderr)


def test_serve_api_fails_closed_without_gate_env() -> None:
    proc = _run(_env())
    assert proc.returncode == 2
    assert "supply chain gate is mandatory" in proc.stderr
    assert "GOV_DSH_PROFILE" in proc.stderr and "GOV_SUPPLY_ALLOWLIST" in proc.stderr
