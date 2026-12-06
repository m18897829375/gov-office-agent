"""边界哈希：C5 summary / C6 报告共用；只读目录，不写任何被哈希文件。"""

from __future__ import annotations

import hashlib
import locale
import re
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PROJECT = ROOT.parent
WORKSPACE = PROJECT.parent / "workspace"

try:  # 与 PowerShell 的 zh-CN CurrentCulture 排序对齐
    locale.setlocale(locale.LC_ALL, "")
except locale.Error:  # pragma: no cover - 极少数无 locale 环境
    pass

DIRS: dict[str, Path] = {
    "src": ROOT / "src",
    "policy": ROOT / "policy",
    "controlplane": ROOT / "controlplane",
    "pacer": WORKSPACE / "pacer",
    "entry": WORKSPACE / "entry",
    "tasks": WORKSPACE / "tasks",
    "eval-v1": WORKSPACE / "eval-v1",
    "compliance-v1": PROJECT / "compliance-v1",
}

EXTENSIONS = {
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".mjs",
    ".cjs",
    ".json",
    ".yaml",
    ".yml",
    ".md",
    ".txt",
    ".toml",
    ".ini",
    ".sql",
}
SKIP = re.compile(
    r"__pycache__|node_modules|\.pytest_cache|\.hypothesis|/runs/|/evidence/|/state/|/\.git/"
)


def _files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    selected = []
    for path in directory.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in EXTENSIONS:
            continue
        normalized = str(path).replace("\\", "/")
        if SKIP.search(normalized):
            continue
        selected.append(path)
    return sorted(
        selected,
        # 与 PowerShell Sort-Object 的 CurrentCultureIgnoreCase 排序对齐；
        # 否则 pacer/tasks/eval-v1/compliance-v1 与 C1–C4 清单的摘要不一致。
        key=lambda item: locale.strxfrm(str(item).lower()),
    )


def hash_tree(directory: str | Path) -> dict[str, Any]:
    root = Path(directory)
    files = _files(root)
    lines = []
    for path in files:
        digest = hashlib.sha256(path.read_bytes()).hexdigest().upper()
        # 与 C1–C4 的 PowerShell 清单一致：Windows 反斜杠相对路径 + 大写哈希
        relative = str(path.relative_to(root))
        lines.append(f"{digest}  {relative}")
    payload = "\n".join(lines).encode("utf-8")
    return {
        "path": str(root),
        "files": len(files),
        "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
    }


def snapshot() -> dict[str, Any]:
    return {name: hash_tree(path) for name, path in DIRS.items()}


__all__ = ["DIRS", "hash_tree", "snapshot"]
