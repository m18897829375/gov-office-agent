#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-03 ① 备份：obs 双库 + 审计链 + 状态/审阅 DB + 语料与索引说明 + 配置/profile 快照。

产物形状（一次备份 = 一个可整体拷走的目录）::

    bk-<YYYYmmddTHHMMSS>-<tier>/
      manifest.json          # 逐文件 sha256 + 行数 + 链登记 + 保留期，恢复的唯一依据
      SHA256SUMS             # 与 manifest 同值的 sha256sum -c 兼容行
      RESTORE.md             # 三行人话恢复说明（指向 ops/restore.py）
      files/
        db/obs/obs.db
        db/obs/obs-dsh.db
        chain/runs/web-v1/audit.jsonl
        chain/runs/web-v1/review_audit.jsonl
        chain/runs/web-v1/journal.ndjson
        state/runs/web-v1/{state,review,api}.db
        state/controlplane/state/state.db
        corpus/{s3-eval-set-v2,s3-regression-set}.jsonl
        corpus/index-inventory.json      # 索引"说明"而非索引本体（见 §索引口径）
        config/...
        profile/...                      # DSH_HOME 的 patch/settings 快照（敏感值脱敏）

为什么 SQLite 走 `Connection.backup()` 而不是 `copy2`
----------------------------------------------------
生产库是 WAL 模式（`obs/store.py`、`review/store.py` 都是），且可能正被写入。
裸拷 `.db` 会丢掉 `-wal` 里已提交但未 checkpoint 的事务，也会拷到撕裂的页。
`sqlite3.Connection.backup()` 是 SQLite 官方的在线备份 API：它在**单个读事务**里搬页，
得到的是一个自洽快照，且不阻塞写者、不改源库任何字节（源库以 `mode=ro` 打开）。

索引口径（只备份"说明"，不备份"本体"）
------------------------------------
`s3-eval/_wp10_index/index` 是 16 MB 的向量/文本库产物，可从语料 + 构建脚本重建，
且属于历史只读产物。备份它既慢又没有恢复价值，所以这里只产出
`corpus/index-inventory.json`：逐文件 `size/mtime/sha256`。恢复时能用它**核对**
索引是否漂移，而不是把索引拷回来。

保留期
------
目录名里的 tier 决定保留天数：`daily` 默认 7 天、`monthly` 默认 30 天。
`prune()` 只删 `--dest` 下匹配 `bk-*-<tier>` 且**目录名时间戳**早于 `keep_days` 的目录；
删之前会把待删清单打出来，`--dry-run` 时只打不删。

只读边界
--------
本脚本只读源文件（SQLite 以 `mode=ro` 打开）、只写 `--dest` 下的新目录。
不碰 `_wp2_e193/demo-run`、`_envsetup-*`、任何 `runs/**` 源文件。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = ROOT / "_wp11_ops" / "backups"
SCHEMA = 1
TOOL = "ops/backup.py"

#: tier → 默认保留天数（任务书"保留期参数（默认 7/30 天）"）
TIER_KEEP_DAYS: dict[str, int] = {"daily": 7, "monthly": 30}

#: 索引本体（不备份，只登记 inventory）的根，相对 ROOT
INDEX_ROOTS: tuple[str, ...] = ("../s3-eval/_wp10_index/index",)

#: DSH profile 里值得快照的文本配置后缀（node_modules / bin / cache 一律不进）
PROFILE_SUFFIXES: tuple[str, ...] = (".yml", ".yaml", ".json", ".toml", ".md")
PROFILE_MAX_BYTES = 512 * 1024


@dataclass(frozen=True)
class FileSpec:
    """一条备份项。

    `target` 是备份目录里的相对路径，**必须显式给**：`state.db` 这个名字在
    `runs/web-v1/` 与 `controlplane/state/` 下各有一份，按 basename 自动推导会撞名。
    """

    category: str
    source: str  # 相对 ROOT（可含 `..`，语料在 harness-v1 之外）
    target: str  # 相对备份根
    kind: str = "file"  # file | sqlite
    chain: str = ""  # control | review | ""（供 restore 做 verify_chain）
    required: bool = True
    note: str = ""


#: 备份清单（顺序即 manifest 顺序，便于人读）
SPECS: tuple[FileSpec, ...] = (
    # ---- ① 观测双库 ----
    FileSpec("db", "obs/obs.db", "db/obs/obs.db", "sqlite", note="D1 观测库（四表）"),
    FileSpec("db", "obs/obs-dsh.db", "db/obs/obs-dsh.db", "sqlite", note="DSH 侧观测库"),
    # ---- ② 审计链（单链文件；合并视图 audit.ndjson 不是单链，不备份） ----
    FileSpec("chain", "runs/web-v1/audit.jsonl", "chain/runs/web-v1/audit.jsonl", chain="control",
             note="控制链，verify_chain 可判"),
    FileSpec("chain", "runs/web-v1/review_audit.jsonl", "chain/runs/web-v1/review_audit.jsonl",
             chain="review", note="人审链，verify_chain 可判"),
    FileSpec("chain", "runs/web-v1/journal.ndjson", "chain/runs/web-v1/journal.ndjson",
             note="工具调用 journal（join 与幂等的事实源）"),
    # ---- ③ 状态机 / 审阅 / API DB ----
    FileSpec("state", "runs/web-v1/state.db", "state/runs/web-v1/state.db", "sqlite",
             note="控制面状态机"),
    FileSpec("state", "runs/web-v1/review.db", "state/runs/web-v1/review.db", "sqlite",
             note="人审库"),
    FileSpec("state", "runs/web-v1/api.db", "state/runs/web-v1/api.db", "sqlite",
             note="API 幂等/待办"),
    FileSpec("state", "controlplane/state/state.db", "state/controlplane/state/state.db", "sqlite",
             note="控制面独立实例库"),
    # ---- ④ 语料与索引说明 ----
    FileSpec("corpus", "../s3-eval/s3-eval-set-v2.jsonl", "corpus/s3-eval-set-v2.jsonl",
             note="S3 评测集 v2（71 条）"),
    FileSpec("corpus", "../s3-eval/s3-regression-set.jsonl", "corpus/s3-regression-set.jsonl",
             note="S3 回归集 27 条断言"),
    FileSpec("corpus", "../s3-eval/_wp10_index/index/corpus-combined.jsonl",
             "corpus/corpus-combined.jsonl", required=False, note="合并语料（索引的输入侧）"),
    # ---- ⑤ 配置快照 ----
    FileSpec("config", "policy/policy.yaml", "config/policy/policy.yaml"),
    FileSpec("config", "policy/tools.yaml", "config/policy/tools.yaml"),
    FileSpec("config", "policy/policy.rules.json", "config/policy/policy.rules.json"),
    FileSpec("config", "policy/opa.rego", "config/policy/opa.rego"),
    FileSpec("config", "policy/opa.meta.json", "config/policy/opa.meta.json"),
    FileSpec("config", "eval/thresholds.yaml", "config/eval/thresholds.yaml"),
    FileSpec("config", "obs/budgets.yaml", "config/obs/budgets.yaml"),
    FileSpec("config", "ops/capacity.yaml", "config/ops/capacity.yaml", required=False),
    FileSpec("config", "pytest.ini", "config/pytest.ini"),
    FileSpec("config", "requirements-m1.txt", "config/requirements-m1.txt"),
    FileSpec("config", "deploy/gov.env.example", "config/deploy/gov.env.example", required=False),
    FileSpec("config", "deploy/systemd/gov-api.service", "config/deploy/systemd/gov-api.service",
             required=False),
    FileSpec("config", "deploy/systemd/gov-opa.service", "config/deploy/systemd/gov-opa.service",
             required=False),
    FileSpec("config", "doc/env-2026-11-27.md", "config/doc/env-2026-11-27.md", required=False,
             note="远端引擎参数快照（容量核对的本地事实源）"),
    FileSpec("config", "_wp4_e195/version-freeze.md", "config/_wp4_e195/version-freeze.md",
             required=False, note="DSH 版本冻结基线"),
)

#: 这些名字出现在 profile 配置里一律脱敏（值换 `***REDACTED***`，键保留）
_SECRET_KEY_RE = re.compile(
    r"(?im)^(\s*[-#]?\s*[A-Za-z0-9_.-]*(?:key|token|secret|password|passwd|credential|"
    r"authorization|cookie)[A-Za-z0-9_.-]*\s*[:=]\s*)(.+)$"
)
_SECRET_VALUE_RE = re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,}|gh[pousr]_[A-Za-z0-9]{16,}|"
                             r"Bearer\s+[A-Za-z0-9._\-]{8,})")
REDACTED = "***REDACTED***"


class BackupError(RuntimeError):
    """备份前置条件不满足（源缺失/目标非法）。"""


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now().astimezone()


def _sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _rel(path: Path, base: Path) -> str:
    try:
        return str(path.resolve().relative_to(base.resolve())).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def _table_counts(db: Path) -> dict[str, int]:
    """所有用户表行数。打不开就抛，绝不静默返回空 dict（空 dict 会被误读成"表全空"）。"""
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        tables = [
            row[0]
            for row in con.execute(
                "select name from sqlite_master where type='table' "
                "and name not like 'sqlite_%' order by name"
            )
        ]
        return {name: int(con.execute(f'select count(*) from "{name}"').fetchone()[0])
                for name in tables}
    finally:
        con.close()


def _integrity(db: Path) -> str:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        return str(con.execute("pragma quick_check").fetchone()[0])
    finally:
        con.close()


def _sqlite_snapshot(src: Path, dst: Path) -> dict[str, Any]:
    """在线备份一个 SQLite 库到 `dst`（源以只读 URI 打开，不写源）。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    source = sqlite3.connect(f"file:{src.as_posix()}?mode=ro", uri=True)
    target = sqlite3.connect(str(dst))
    try:
        source.backup(target)
        # 备份产物必须是单文件（不带 -wal）：后面要按字节做 sha256 与整体拷走
        target.execute("pragma journal_mode=delete")
        target.commit()
    finally:
        target.close()
        source.close()
    return {"quick_check": _integrity(dst), "rows": _table_counts(dst)}


def redact(text: str) -> tuple[str, bool]:
    """把配置文本里的疑似凭据值替换成 `***REDACTED***`；返回 `(文本, 是否改过)`。"""
    changed = False

    def _line(match: re.Match[str]) -> str:
        nonlocal changed
        key, value = match.group(1), match.group(2)
        stripped = value.strip().strip("'\"")
        if not stripped or stripped in {"", "null", "~", "none", "None"} or REDACTED in value:
            return match.group(0)
        if stripped.startswith("${") or stripped.startswith("$env:") or stripped.startswith("<"):
            return match.group(0)  # 占位符/环境变量引用，本身不含凭据
        changed = True
        return f"{key}{REDACTED}"

    out = _SECRET_KEY_RE.sub(_line, text)
    out, n = _SECRET_VALUE_RE.subn(REDACTED, out)
    return out, changed or bool(n)


def _inventory(base: Path) -> dict[str, Any]:
    """目录指纹：`{files:[{path,bytes,mtime,sha256}], totals}`。用于"索引说明"。"""
    files: list[dict[str, Any]] = []
    if not base.is_dir():
        return {"base": str(base), "exists": False, "files": [], "totals": {}}
    for path in sorted(base.rglob("*")):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            st = path.stat()
        except OSError:
            continue
        files.append(
            {
                "path": _rel(path, base),
                "bytes": st.st_size,
                "mtime": int(st.st_mtime),
                "sha256": _sha256(path),
            }
        )
    return {
        "base": str(base),
        "exists": True,
        "files": files,
        "totals": {
            "files": len(files),
            "bytes": sum(item["bytes"] for item in files),
            "sha256_of_list": hashlib.sha256(
                "\n".join(f"{i['path']}:{i['sha256']}" for i in files).encode("utf-8")
            ).hexdigest(),
        },
    }


def _dsh_home() -> Path | None:
    explicit = os.environ.get("DSH_HOME")
    if explicit and Path(explicit).is_dir():
        return Path(explicit)
    home = Path(os.environ.get("USERPROFILE") or os.environ.get("HOME") or "")
    candidate = home / ".dsh"
    return candidate if candidate.is_dir() else None


def _walk_files(base: Path, skip_dirs: frozenset[str]) -> list[Path]:
    """`os.walk` + 目录名剪枝 + 忽略 OSError。

    不能用 `Path.rglob("*")`：`~/.dsh/profiles/node_modules` 下有断掉的 junction，
    rglob 在**遍历阶段**就会抛 `WinError 3`，连 `is_file()` 都到不了。
    """
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(base, onerror=lambda _e: None):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for name in sorted(filenames):
            path = Path(dirpath) / name
            try:
                if path.is_symlink() or not path.is_file():
                    continue
            except OSError:
                continue
            found.append(path)
    return found


def _profile_specs() -> list[FileSpec]:
    """DSH_HOME 下的 patch/settings 快照（脱敏后写入 `profile/`）。"""
    home = _dsh_home()
    if home is None:
        return []
    specs: list[FileSpec] = []
    candidates = [home / "AGENTS.md"]
    for pattern in ("settings*.yaml", "settings*.yml", "*.config.json"):
        candidates.extend(sorted(home.glob(pattern)))
    profiles = home / "profiles"
    if profiles.is_dir():
        for path in _walk_files(profiles, frozenset({"node_modules", "bin", "cache",
                                                    "__pycache__", ".git"})):
            if path.suffix.lower() not in PROFILE_SUFFIXES:
                continue
            try:
                if path.stat().st_size > PROFILE_MAX_BYTES:
                    continue
            except OSError:
                continue
            candidates.append(path)
    seen: set[str] = set()
    for path in candidates:
        try:
            if not path.is_file():
                continue
        except OSError:
            continue
        rel = _rel(path, home)
        if rel in seen:
            continue
        seen.add(rel)
        specs.append(
            FileSpec("profile", str(path), f"profile/{rel}", required=False,
                     note="DSH_HOME 快照（敏感值脱敏）")
        )
    return specs


# ---------------------------------------------------------------------------
# 备份
# ---------------------------------------------------------------------------


def _copy_plain(src: Path, dst: Path) -> dict[str, Any]:
    dst.parent.mkdir(parents=True, exist_ok=True)
    redacted = False
    if dst.suffix.lower() in PROFILE_SUFFIXES or dst.name == "AGENTS.md":
        text = src.read_text(encoding="utf-8", errors="replace")
        text, redacted = redact(text)
        dst.write_text(text, encoding="utf-8", newline="\n")
    else:
        shutil.copy2(src, dst)
    return {"redacted": redacted}


def _runtime_specs(runtime: Path) -> list[FileSpec]:
    """Capture one quiescent product run and its local revision/session evidence."""
    paths = [("review.db", "sqlite"), ("state.db", "sqlite"), ("api.db", "sqlite"),
             ("audit.jsonl", "file"), ("review_audit.jsonl", "file"), ("journal.ndjson", "file")]
    for pattern in ("review.db.library-files/*", "artifacts/*/r*/*.md", "dsh/*/meta.json", "dsh/*/events.jsonl",
                    "dsh/*/session.v4.jsonl", "dsh/*/stderr.log", "trajectory.jsonl",
                    "world.json", "mcp-links.ndjson", "approval-audit.ndjson", "exec-audit.ndjson"):
        paths.extend((p.relative_to(runtime).as_posix(), "file") for p in sorted(runtime.glob(pattern)) if p.is_file())
    return [FileSpec("runtime", str(runtime / name), f"runtime/{name}", kind,
                     chain={"audit.jsonl": "control", "review_audit.jsonl": "review"}.get(name, ""))
            for name, kind in paths]


def run_backup(
    *,
    root: Path = ROOT,
    dest: Path = DEFAULT_DEST,
    tier: str = "daily",
    keep_days: int | None = None,
    tag: str = "",
    dry_run: bool = False,
    include_profile: bool = True,
    include_index: bool = True,
    extra_chains: Iterable[str] = (),
    runtime_root: Path | None = None,
    prune: bool = True,
) -> dict[str, Any]:
    """执行一次备份，返回 manifest（同时落盘）。失败抛 `BackupError`。"""
    if tier not in TIER_KEEP_DAYS:
        raise BackupError(f"未知 tier: {tier}（允许 {sorted(TIER_KEEP_DAYS)}）")
    keep = TIER_KEEP_DAYS[tier] if keep_days is None else int(keep_days)
    stamp = _now().strftime("%Y%m%dT%H%M%S")
    name = f"bk-{stamp}-{tier}" + (f"-{tag}" if tag else "")
    bdir = dest / name

    specs = _runtime_specs(runtime_root.resolve()) if runtime_root else list(SPECS)
    if not runtime_root:
        for blob in sorted((root / "runs/web-v1/review.db.library-files").glob("*")):
            if blob.is_file():
                rel = blob.relative_to(root).as_posix()
                specs.append(FileSpec("state", rel, "state/"+rel))
    if include_profile and not runtime_root:
        specs.extend(_profile_specs())
    for idx, rel in enumerate(extra_chains):
        source = Path(rel)
        if not source.is_absolute():
            source = root / rel
        specs.append(
            FileSpec("chain", str(source), f"chain/extra/{idx}-{source.name}",
                     chain="review" if "review" in source.name.lower() else "control")
        )

    executed_at = _now().isoformat(timespec="seconds")
    started = time.perf_counter()
    items: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    missing_required: list[str] = []

    if not dry_run:
        bdir.mkdir(parents=True, exist_ok=False)

    for spec in specs:
        src = Path(spec.source)
        if not src.is_absolute():
            src = root / spec.source
        if not src.is_file():
            entry = {"category": spec.category, "source": spec.source,
                     "reason": "source missing", "required": spec.required}
            skipped.append(entry)
            if spec.required:
                missing_required.append(spec.source)
            continue
        st = src.stat()
        item: dict[str, Any] = {
            "category": spec.category,
            "source": str(src).replace("\\", "/"),
            "source_rel": _rel(src, root),
            "target": f"files/{spec.target}",
            "kind": spec.kind,
            "chain": spec.chain or None,
            "note": spec.note,
            "bytes": st.st_size,
            "mtime": int(st.st_mtime),
        }
        dst = bdir / "files" / spec.target
        if dry_run:
            item["sha256"] = _sha256(src)
            if spec.kind == "sqlite":
                item.update(quick_check=_integrity(src), rows=_table_counts(src))
            items.append(item)
            continue
        if spec.kind == "sqlite":
            info = _sqlite_snapshot(src, dst)
            item.update(info)
        elif spec.category == "runtime":
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        else:
            meta = _copy_plain(src, dst)
            item.update(meta)
        item["bytes_backup"] = dst.stat().st_size
        item["sha256"] = _sha256(dst)
        item["source_sha256"] = _sha256(src) if spec.kind != "sqlite" else None
        items.append(item)

    # 索引说明（只登记指纹，不拷本体）
    index_entries: list[dict[str, Any]] = []
    if include_index and not dry_run and not runtime_root:
        for rel in INDEX_ROOTS:
            base = (root / rel).resolve()
            inv = _inventory(base)
            out = bdir / "files" / "corpus" / (
                "index-inventory.json" if len(INDEX_ROOTS) == 1
                else f"index-inventory-{base.name}.json"
            )
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(inv, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                           encoding="utf-8")
            inv_item = {
                "category": "index-inventory",
                "source": str(base).replace("\\", "/"),
                "source_rel": _rel(base, root),
                "target": f"files/{_rel(out, bdir)}",
                "kind": "inventory",
                "restorable": False,
                "note": "索引本体按语料+构建脚本可重建；此处只登记指纹用于漂移核对",
                "files": len(inv.get("files") or []),
                "bytes": (inv.get("totals") or {}).get("bytes", 0),
                "bytes_backup": out.stat().st_size,
                "sha256": _sha256(out),
            }
            items.append(inv_item)
            index_entries.append({"base": str(base), "files": inv_item["files"],
                                  "bytes": inv_item["bytes"],
                                  "sha256_of_list": (inv.get("totals") or {}).get("sha256_of_list")})

    elapsed = round(time.perf_counter() - started, 3)
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "tool": TOOL,
        "backup_id": name,
        "created_at": executed_at,
        "tier": tier,
        "keep_days": keep,
        "root": str(root).replace("\\", "/"),
        "dry_run": dry_run,
        "python": sys.version.split()[0],
        "dsh_version_frozen": _frozen_dsh_version(root),
        "items": items,
        "skipped": skipped,
        "missing_required": missing_required,
        "index": index_entries,
        "totals": {
            "items": len(items),
            "files": sum(1 for i in items if i["kind"] in {"file", "sqlite"}),
            "inventories": sum(1 for i in items if i["kind"] == "inventory"),
            "bytes_backup": sum(int(i.get("bytes_backup") or i.get("bytes") or 0) for i in items),
            "by_category": _by_category(items),
        },
        "elapsed_s": elapsed,
        "ok": not missing_required,
    }

    if dry_run:
        manifest["backup_dir"] = str(bdir).replace("\\", "/") + "（dry-run 未创建）"
        return manifest

    manifest["backup_dir"] = str(bdir).replace("\\", "/")
    (bdir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (bdir / "SHA256SUMS").write_text(_sums_text(manifest), encoding="utf-8", newline="\n")
    (bdir / "RESTORE.md").write_text(_restore_hint(manifest), encoding="utf-8", newline="\n")

    if prune:
        manifest["prune"] = prune_old(dest=dest, tier=tier, keep_days=keep, dry_run=dry_run)
        (bdir / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return manifest


def _by_category(items: Iterable[Mapping[str, Any]]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for item in items:
        cat = str(item.get("category"))
        slot = out.setdefault(cat, {"items": 0, "bytes": 0})
        slot["items"] += 1
        slot["bytes"] += int(item.get("bytes_backup") or item.get("bytes") or 0)
    return dict(sorted(out.items()))


def _frozen_dsh_version(root: Path) -> str | None:
    """从版本冻结基线里读出被冻结的 DSH 版本（不启动 dsh，不联网）。"""
    doc = root / "_wp4_e195" / "version-freeze.md"
    if not doc.is_file():
        return None
    match = re.search(r"0\.\d+\.\d+(?:-rc\.\d+)?", doc.read_text(encoding="utf-8"))
    return match.group(0) if match else None


def _sums_text(manifest: Mapping[str, Any]) -> str:
    lines = []
    for item in manifest["items"]:
        digest = item.get("sha256")
        if digest:
            lines.append(f"{digest}  {item['target']}")
    return "\n".join(lines) + "\n"


def _restore_hint(manifest: Mapping[str, Any]) -> str:
    return (
        "# 恢复（不要覆盖生产）\n\n"
        f"备份：`{manifest['backup_id']}`　tier={manifest['tier']}　keep_days={manifest['keep_days']}\n\n"
        "```powershell\n"
        f"python ops/restore.py --backup {manifest['backup_dir']} "
        "--target _wp11_ops/drill/restore-manual --delete-target\n"
        "```\n\n"
        "`restore.py` 只往 `--target` 写，断言：逐文件 sha256 == manifest、SQLite "
        "`quick_check=ok`、逐表行数 == manifest、审计链 `verify_chain()` True，并记录 RTO。\n"
    )


def prune_old(*, dest: Path, tier: str, keep_days: int, dry_run: bool = False) -> dict[str, Any]:
    """删 `dest` 下同 tier、目录名时间戳超过 `keep_days` 的备份目录。"""
    removed: list[dict[str, Any]] = []
    kept: list[str] = []
    now = _now()
    pattern = re.compile(rf"^bk-(\d{{8}}T\d{{6}})-{re.escape(tier)}(?:-|$)")
    if not dest.is_dir():
        return {"scanned": 0, "removed": removed, "kept": kept, "dry_run": dry_run}
    scanned = 0
    for entry in sorted(dest.iterdir()):
        if not entry.is_dir():
            continue
        match = pattern.match(entry.name)
        if not match:
            continue
        scanned += 1
        stamp = datetime.strptime(match.group(1), "%Y%m%dT%H%M%S").astimezone()
        age_days = (now - stamp).total_seconds() / 86400.0
        if age_days <= keep_days:
            kept.append(entry.name)
            continue
        record = {"backup_id": entry.name, "age_days": round(age_days, 2),
                  "bytes": sum(f.stat().st_size for f in entry.rglob("*") if f.is_file())}
        if not dry_run:
            shutil.rmtree(entry)
        removed.append(record)
    return {"scanned": scanned, "keep_days": keep_days, "removed": removed,
            "kept": kept, "dry_run": dry_run}


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="P1-03 备份（obs 双库/审计链/状态/语料索引/配置 profile）")
    ap.add_argument("--dest", default=str(DEFAULT_DEST), help="备份根目录")
    ap.add_argument("--tier", default="daily", choices=sorted(TIER_KEEP_DAYS))
    ap.add_argument("--keep-days", type=int, default=None,
                    help="保留天数（默认 daily=7 / monthly=30）")
    ap.add_argument("--tag", default="", help="备份目录名后缀，如 drill1")
    ap.add_argument("--dry-run", action="store_true", help="只算哈希与行数，不落盘")
    ap.add_argument("--runtime-root", type=Path, help="仅备份已停止写入的单一运行目录，含逐版产物与会话证据")
    ap.add_argument("--no-profile", action="store_true", help="跳过 DSH_HOME 快照")
    ap.add_argument("--no-index", action="store_true", help="跳过索引指纹")
    ap.add_argument("--no-prune", action="store_true", help="不清理过期备份")
    ap.add_argument("--extra-chain", action="append", default=[],
                    help="额外审计链文件（可重复）")
    ap.add_argument("--out", default="", help="把 manifest JSON 另存到这里（证据用）")
    ap.add_argument("--json", dest="as_json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        manifest = run_backup(
            dest=Path(args.dest),
            tier=args.tier,
            keep_days=args.keep_days,
            tag=args.tag,
            dry_run=args.dry_run,
            include_profile=not args.no_profile,
            include_index=not args.no_index,
            extra_chains=args.extra_chain,
            runtime_root=args.runtime_root,
            prune=not args.no_prune,
        )
    except (BackupError, OSError, sqlite3.Error) as exc:
        print(f"[backup] FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                       encoding="utf-8", newline="\n")

    if args.as_json:
        print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
        return 0 if manifest["ok"] else 1

    print(f"[backup] {'DRY-RUN' if manifest['dry_run'] else '写入'} {manifest['backup_dir']}")
    print(f"[backup] tier={manifest['tier']} keep_days={manifest['keep_days']} "
          f"items={manifest['totals']['items']} bytes={manifest['totals']['bytes_backup']}")
    print(f"[backup] elapsed={manifest['elapsed_s']}s dsh={manifest['dsh_version_frozen']}")
    for cat, slot in manifest["totals"]["by_category"].items():
        print(f"  {cat:16s} items={slot['items']:<3d} bytes={slot['bytes']}")
    for miss in manifest["missing_required"]:
        print(f"  MISSING(required) {miss}")
    for skip in manifest["skipped"]:
        print(f"  SKIP {skip['category']:8s} {skip['source']} — {skip['reason']}"
              f"{'（required）' if skip['required'] else ''}")
    pruned = (manifest.get("prune") or {}).get("removed") or []
    if pruned:
        print(f"[backup] 清理过期备份 {len(pruned)} 个：{[p['backup_id'] for p in pruned]}")
    print(f"[backup] 结论：{'PASS' if manifest['ok'] else 'FAIL'}"
          f"（required 缺失 {len(manifest['missing_required'])} 项）")
    return 0 if manifest["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
