#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 P1-02 的变更 diff（项目非 git，用 difflib 对照 `_wp11_sso/backup/` 原始文件）。

输出：`_wp11_sso/changes.diff`（unified diff，含所有被修改的既有文件）。
新增文件不产生 diff，清单见 `_wp11_sso/README.md` 与 `P1-02-REPORT.md`。
"""

from __future__ import annotations

import difflib
import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUP = ROOT / "_wp11_sso" / "backup"
OUT = ROOT / "_wp11_sso" / "changes.diff"
TS = "20261130-230435"

# 修改过的既有文件 → 备份文件名
MODIFIED: dict[str, str] = {
    "api/auth.py": f"auth.py.{TS}.bak",
    "api/app.py": f"app.py.{TS}.bak",
    "authz/identity.py": f"identity.py.{TS}.bak",
    "src/gov_harness/gateway.py": f"gateway.py.{TS}.bak",
    "scripts/web_server.py": f"web_server.py.{TS}.bak",
    "tests/test_authz_identity.py": f"test_authz_identity.py.{TS}.bak",
    "tests/test_api_auth_mode.py": f"test_api_auth_mode.py.{TS}.bak",
    "authz/README.md": f"authz-README.md.{TS}.bak",
    "web/README.md": f"web-README.md.{TS}.bak",
    "deploy/gov.env.example": f"gov.env.example.{TS}.bak",
}


def main() -> int:
    chunks: list[str] = []
    for rel, backup_name in MODIFIED.items():
        current = ROOT / rel
        backup = BACKUP / backup_name
        if not backup.is_file():
            raise SystemExit(f"missing backup: {backup}")
        old = backup.read_text(encoding="utf-8").splitlines(keepends=True)
        new = current.read_text(encoding="utf-8").splitlines(keepends=True)
        diff = list(
            difflib.unified_diff(
                old,
                new,
                fromfile=f"a/{rel}",
                tofile=f"b/{rel}",
                n=3,
            )
        )
        if not diff:
            raise SystemExit(f"no change detected for {rel}")
        chunks.append(f"# ===== {rel} =====")
        chunks.extend(line if line.endswith("\n") else line + "\n" for line in diff)
        chunks.append("\n")
    OUT.write_text("".join(chunks), encoding="utf-8")

    manifest = []
    for rel, backup_name in MODIFIED.items():
        current = ROOT / rel
        old = (BACKUP / backup_name).read_bytes()
        new = current.read_bytes()
        manifest.append(
            {
                "file": rel,
                "backup": f"_wp11_sso/backup/{backup_name}",
                "sha256_before": "sha256:" + hashlib.sha256(old).hexdigest(),
                "sha256_after": "sha256:" + hashlib.sha256(new).hexdigest(),
                "lines_before": old.decode("utf-8").count("\n"),
                "lines_after": new.decode("utf-8").count("\n"),
            }
        )
    (ROOT / "_wp11_sso" / "manifest.json").write_text(
        __import__("json").dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes, {len(MODIFIED)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
