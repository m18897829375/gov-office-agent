#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""构建离线安装包（跨平台）。

构建期**允许联网**（仅 `pip download`），安装期一律 `--no-index`。

产物（每个 profile 一套 manifest + checksums）：
    bundle/wheels/                    Windows x86_64 的 wheel
    bundle/manifest.json              对应 manifest（platform=windows-x86_64）
    bundle/checksums.txt
    bundle/wheels-linux-cp311/        Linux x86_64 / CPython 3.11 的 wheel
    bundle/manifest-linux-cp311.json
    bundle/checksums-linux-cp311.txt
    bundle/wheels-linux-cp312/        Linux x86_64 / CPython 3.12
    bundle/manifest-linux-cp312.json
    bundle/checksums-linux-cp312.txt
    bundle/tree/                      源码快照（所有 profile 共用）

用法：
    python build_bundle.py                          # 默认 windows + linux(cp311,cp312)
    python build_bundle.py --profiles windows
    python build_bundle.py --linux-pythons 312
    python build_bundle.py --wheels-only
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[1]          # harness-v1/deploy
HARNESS = DEPLOY.parent                                # harness-v1
REPO = HARNESS.parent                                  # agent开发项目
BUNDLE = DEPLOY / "bundle"

# 运行期必需目录：安装后 `import`/启动链路会用到，缺一即包不可用。
# 漂移史：T34 新增 authz/ 后曾忘记加入，导致 `import api.app` → ModuleNotFoundError: authz。
RUNTIME_DIRS = [
    "src",       # gov_harness
    "api",       # FastAPI 应用
    "authz",     # T34 身份适配器（api.app 直接 import）
    "context",   # 装配/压缩/记忆
    "eval",      # 门禁/回归
    "tools",     # 回归验收、工具适配器与版本指纹
    "ops",       # 运行目录备份、恢复与装后运维自检
    "obs",       # 观测/成本/采样
    "training",  # 数据集/回放/飞轮
    "policy",    # 策略与编译产物
    "plugins",   # L1/L2 DSH 插件
    "scripts",   # 运维脚本（含 web_server.py，gov-web.service 直接跑它）
    "tests",     # 装后自检要跑
    "supply",    # 供应链闸门（serve_api 直接 import）
    "dsh",       # WP13-B2b2：DSH headless 接线 / profile / setup_home（**不含 dsh-home**）
    "mcp",       # WP13-B2b2：业务 MCP server（profile 的 mcp-business 直接拉起它）
    # 下面三个是 WP13-B2b2 装后自检暴露的**既有缺口**（此前 install 后 `import api.app`
    # 直接 ModuleNotFoundError: review）：它们被 api / mcp / scripts 直接 import 或按路径读，
    # 必须随包走，否则 DSH 业务 MCP server 与 Web 入口都起不来。
    "review",    # 业务状态机（api.scenarios / mcp.business_server 直接 import）
    "scenarios", # 场景服务/生成器/校验器/e2e fixtures（api.scenarios、dsh_generator）
    "web",       # UI 静态页（scripts/web_server.py 的 WEB_DIR，缺了直接 exit 2）
]

# 运行期目录里必须**逐文件**存在的关键文件（目录非空 ≠ 该有的文件在）。
# 历史事故类比：dsh/ 只打进了 profile、漏了 setup_home.py，装完 home 部署不起来。
REQUIRED_TREE_FILES = [
    "dsh/setup_home.py",
    "dsh/run_task.py",
    "dsh/profile/cordis.patch.yml",
    "dsh/policy.dsh.rules.json",
    "dsh/README.md",
    "mcp/business_server.py",
    "review/__init__.py",
    "ops/backup.py",
    "ops/restore.py",
    "scenarios/__init__.py",
    "scenarios/dsh_generator.py",
    "scenarios/e2e/fixtures/s2_demo.json",
    "api/file_library.py",
    "scenarios/word_export.py",
    "scenarios/file_library.py",
    "web/library.js",
    "web/index.html",
]

# **绝对不许**进包的目录（运行期数据/依赖树，不是源码）：
#   dsh/dsh-home 是**业务隔离 home**，含 sessions/（会话 JSONL）、storages/、
#   profiles/biz/node_modules/——那是运行期状态，随包发会把宿主会话/依赖带出去，
#   也会让包体积失控。
FORBIDDEN_TREE_DIRS = ["dsh/dsh-home"]

# 文档/设计/模板类：进包便于现场查阅与「装后自检」引用，但**不参与运行期自检**。
OPTIONAL_DIRS = ["doc", "sandbox"]

# 装后 pytest 会引用、但不属于运行期代码的**少量**夹具（相对 harness-v1）。
# 历史事故（T37）：漏打 spike 下的 policy fixture → Linux 装后
# `test_egress_policy::test_fixtures_used_by_plugins_declare_network` 失败。
# 只放这几个小 JSON，不打包整个 spike/。
INCLUDE_EXTRA_FILES = [
    "controlplane/__init__.py",
    "controlplane/lab_gateway.py",
    "controlplane/lab_gateway_server.py",
    "controlplane/policy.yaml",
    "spike/m2-pre-execute/policy/e2e-policy.rules.json",
    "spike/m2-approval/policy/e2e-policy.rules.json",
    "spike/m2-closed/policy/lab.rules.json",
]

INCLUDE_DIRS = RUNTIME_DIRS + OPTIONAL_DIRS
INCLUDE_FILES = ["pytest.ini", "requirements-m1.txt", "README.md"]
INCLUDE_DOCS = True
S3_REGRESSION_FILES = ("s3-eval/s3-regression-set.jsonl", "s3-eval/s3-eval-set-v2.jsonl")

# deploy/ 下随 tree 一起发布的文件（单一清单，main() 与 _expected_tree_paths() 共用，
# 避免"应进未进"的判定与实际复制逻辑各说各话）：
#   - serve_api.py / gov.env.example / runbook.md / README.md：systemd ExecStart 与运维查阅；
#   - install_dsh.* / dsh-runtime/README.md：换机时在没有构建机的机器上装 DSH 离线 payload；
#   - systemd/*.service：单元安装（gov-api / gov-web / 可选 gov-opa）。
DEPLOY_TREE_FILES = [
    "serve_api.py",
    "gov.env.example",
    "runbook.md",
    "README.md",
    "install_dsh.ps1",
    "install_dsh.sh",
    "dsh-runtime/README.md",
]
DEPLOY_TREE_UNIT_GLOB = "systemd/*"

EXCLUDE_NAMES = {
    "experiments", "spike", "runs", "node_modules", "__pycache__",
    ".pytest_cache", ".hypothesis", ".venv", ".git",
    # WP13-B2b2：DSH 隔离 home 是运行期状态（sessions/storages/node_modules），
    # 不进包；模板（dsh/profile/cordis.patch.yml）与 setup_home.py 才进包。
    "dsh-home",
}
EXCLUDE_SUFFIX = (".pyc", ".db", ".db-wal", ".db-shm", ".log")

# 只在 Windows 上安装的包（依赖标记 `sys_platform == "win32"`，当前只有 mcp→pywin32）。
# pip 的 `--platform` 不按目标平台重算环境标记，为 Linux 解析时必须先剔掉，
# 否则 `pip download --platform manylinux…` 会去找 pywin32 的 manylinux wheel 并失败。
WINDOWS_ONLY_DISTS = {"pywin32"}
_CLOSURE_CACHE: dict[str, list[str]] = {}

# Linux 平台标签（多写几个，兼容 manylinux2014 / 2_17 / 2_28 的 wheel）
LINUX_PLATFORMS = [
    "manylinux2014_x86_64",
    "manylinux_2_17_x86_64",
    "manylinux_2_28_x86_64",
]


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _skip(path: Path) -> bool:
    return bool(set(path.parts) & EXCLUDE_NAMES) or path.suffix in EXCLUDE_SUFFIX


def verify_tree(hv: Path) -> list[str]:
    """检查 tree/harness-v1/ 下的运行期目录、关键文件与禁用目录。

    返回问题列表（空列表 = 通过）：
      - 每个 `RUNTIME_DIRS` 必须存在且非空（doc/ 属可选文档，缺了不影响启动）；
      - 每个 `REQUIRED_TREE_FILES` 必须存在（目录非空 ≠ 该有的文件在）；
      - 每个 `FORBIDDEN_TREE_DIRS` 必须**不存在**（运行期状态不许随包发）。
    """
    missing: list[str] = []
    for d in RUNTIME_DIRS:
        p = hv / d
        if not p.is_dir():
            missing.append(f"{d}/ (missing)")
            continue
        files = [f for f in p.rglob("*") if f.is_file()
                 and f.suffix not in (".pyc",)]
        if not files:
            missing.append(f"{d}/ (empty)")
    for rel in REQUIRED_TREE_FILES:
        if not (hv / rel).is_file():
            missing.append(f"{rel} (missing file)")
    for rel in FORBIDDEN_TREE_DIRS:
        if (hv / rel).exists():
            missing.append(f"{rel} (MUST NOT be packaged)")
    return missing


def dedupe_tree(tree_files: list[dict]) -> list[dict]:
    """按 path 去重（README.md 既在 INCLUDE_FILES 又在 *.md 通配里，会重复两次）。"""
    seen: dict[str, dict] = {}
    for f in tree_files:
        seen.setdefault(str(f["path"]), f)
    return [seen[k] for k in sorted(seen)]


def agent_eval_source() -> Path | None:
    """评测夹具来源：`$AGENT_EVAL_ROOT` → 仓库同级 `agent-eval-v1/`。

    与 `eval/gate.py::resolve_agent_eval_root` 的回退链同源。**缺失时不静默丢包**：
    `main()` 默认 `return 2`（可用 `--allow-missing-eval` 显式放行）。
    历史事故（WP13-B2b2）：同级 `agent-eval-v1/` 被清理后重跑构建，tree 里的夹具被
    **静默删掉**，装后 `pytest` 多出 15 个 skip（`eval/gate` 固定预测集缺失）。
    """
    raw = str(os.environ.get("AGENT_EVAL_ROOT") or "").strip()
    cand = Path(raw) if raw else REPO / "agent-eval-v1"
    return cand if cand.is_dir() else None


def _work_path(rel: str) -> Path | None:
    """tree 内相对路径 -> 工作区真实路径。"""
    if rel in S3_REGRESSION_FILES:
        return REPO / rel
    if rel.startswith("harness-v1/"):
        return HARNESS / rel[len("harness-v1/"):]
    if rel.startswith("agent-eval-v1/"):
        src = agent_eval_source()
        if src is None:
            return None
        return src / rel[len("agent-eval-v1/"):]
    return None


def _expected_tree_paths() -> set[str]:
    """枚举**应当**进 tree 的所有文件（镜像 main() 的收集逻辑）。"""
    out: set[str] = set(S3_REGRESSION_FILES)

    def walk(src: Path, label: str, ex: set[str]) -> None:
        for dirpath, dirnames, filenames in os.walk(src):
            d = Path(dirpath)
            dirnames[:] = [x for x in dirnames if x not in ex]
            for name in filenames:
                p = d / name
                rel = p.relative_to(src)
                if set(rel.parts) & ex or rel.suffix in EXCLUDE_SUFFIX:
                    continue
                out.add(f"{label}/{rel.as_posix()}")

    for d in INCLUDE_DIRS:
        src = HARNESS / d
        if src.is_dir():
            walk(src, f"harness-v1/{d}", EXCLUDE_NAMES)
    for f in INCLUDE_FILES:
        if (HARNESS / f).is_file():
            out.add(f"harness-v1/{f}")
    if INCLUDE_DOCS:
        for doc in HARNESS.glob("*.md"):
            out.add(f"harness-v1/{doc.name}")
    for rel in DEPLOY_TREE_FILES:
        if (DEPLOY / rel).is_file():
            out.add(f"harness-v1/deploy/{rel}")
    for unit in (DEPLOY / "systemd").glob("*"):
        if unit.is_file():
            out.add(f"harness-v1/deploy/systemd/{unit.name}")
    for rel in INCLUDE_EXTRA_FILES:
        if (HARNESS / rel).is_file():
            out.add(f"harness-v1/{rel}")
    ae = agent_eval_source()
    if ae is not None:
        walk(ae, "agent-eval-v1", EXCLUDE_NAMES - {"runs"})
    return out


def check_tree_consistency(tree_files: list[dict]) -> list[str]:
    """逐文件比 sha256，并检查"应进未进"。

    返回问题清单（空 = 一致）。任何问题都应让构建失败（fail-closed）：
    历史事故（T41）：bundle 里 4 个文件 stale、1 个新文件缺失，装出来的包行为是旧的。
    """
    problems: list[str] = []
    actual: set[str] = set()
    for f in tree_files:
        rel = str(f["path"])
        actual.add(rel)
        src = _work_path(rel)
        if src is None:
            problems.append(f"{rel}: 未知前缀（既非 harness-v1/ 也非 agent-eval-v1/）")
            continue
        if not src.is_file():
            problems.append(f"{rel}: 工作区不存在")
            continue
        got = sha256_file(src)
        if got != f["sha256"]:
            problems.append(
                f"{rel}: STALE（work={got[:12]} tree={str(f['sha256'])[:12]}）"
            )
    for rel in sorted(_expected_tree_paths() - actual):
        problems.append(f"{rel}: 应进包但缺失")
    return problems


def copy_tree(src: Path, dst: Path, manifest_files: list[dict], root_label: str,
              exclude: set[str] | None = None) -> int:
    n = 0
    ex = EXCLUDE_NAMES if exclude is None else exclude
    for dirpath, dirnames, filenames in os.walk(src):
        d = Path(dirpath)
        dirnames[:] = sorted(x for x in dirnames if x not in ex)
        for name in sorted(filenames):
            p = d / name
            rel = p.relative_to(src)
            # 只按**相对路径**判断排除项（否则绝对路径里的 runs/ 会把评测夹具也排掉）
            if set(rel.parts) & ex or rel.suffix in EXCLUDE_SUFFIX:
                continue
            out = dst / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, out)
            manifest_files.append({
                "path": f"{root_label}/{rel.as_posix()}",
                "sha256": sha256_file(out),
                "size": out.stat().st_size,
            })
            n += 1
    return n


def _pip_download(dest: Path, extra: list[str]) -> None:
    """构建期把 wheel 下到 `dest`（安装期一律 `--no-index`，与此无关）。

    Windows profile：直接 `pip download -r requirements-bundle.in`（构建机就是目标平台）。
    Linux profile：pip 的 `--platform` **不会按目标平台重算环境标记**，`mcp==1.27.0`
    依赖里的 `pywin32; sys_platform == "win32"` 会让它去找 pywin32 的 manylinux wheel
    并直接失败。所以先在构建机解析出闭包（`name==version`），再把**同一组版本**
    用 `--platform … --no-deps` 下成目标平台 wheel。
    """
    dest.mkdir(parents=True, exist_ok=True)
    if not extra:
        _run_pip_download(dest, [], ["-r", str(DEPLOY / "requirements-bundle.in")])
        return
    specs = _requirement_specs()
    print(f"[bundle] linux wheel closure: {len(specs)} specs")
    _run_pip_download(dest, [*extra, "--no-deps"], specs)


def _run_pip_download(dest: Path, extra: list[str], requirement_args: list[str]) -> None:
    cmd = [
        sys.executable, "-m", "pip", "download",
        "--only-binary=:all:", "--dest", str(dest),
        *extra,
        *requirement_args,
    ]
    print("[bundle] " + " ".join(cmd))
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stdout[-1500:])
        print(proc.stderr[-3000:], file=sys.stderr)
        raise SystemExit(f"pip download failed rc={proc.returncode}")
    print(proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "")


def _requirement_specs() -> list[str]:
    """在构建机平台解析依赖闭包，返回 `name==version`（去掉 Windows-only 包）。"""
    cached = _CLOSURE_CACHE.get("specs")
    if cached is not None:
        return cached
    tmp = Path(tempfile.mkdtemp(prefix="bundle-closure-"))
    try:
        _run_pip_download(tmp, [], ["-r", str(DEPLOY / "requirements-bundle.in")])
        specs: list[str] = []
        for whl in sorted(tmp.glob("*.whl")):
            name, version = _parse_wheel_name(whl.name)
            if name.lower().replace("_", "-") in WINDOWS_ONLY_DISTS:
                continue
            specs.append(f"{name}=={version}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _CLOSURE_CACHE["specs"] = specs
    return specs


def _wheel_entries(dest: Path) -> list[dict]:
    entries = []
    for w in sorted(dest.glob("*.whl")):
        name, version = _parse_wheel_name(w.name)
        entries.append({
            "kind": "wheel", "name": name, "version": version,
            "filename": w.name, "sha256": sha256_file(w), "size": w.stat().st_size,
            "source": "pypi.org/simple (pip download, build-time)",
        })
    return entries


def _parse_wheel_name(fn: str) -> tuple[str, str]:
    stem = fn[:-4] if fn.endswith(".whl") else fn
    parts = stem.split("-")
    return (parts[0], parts[1]) if len(parts) >= 2 else (stem, "?")


def build_profile(
    name: str,
    *,
    platform_tag: str,
    wheels_dir: Path,
    manifest_name: str,
    checksums_name: str,
    pip_extra: list[str],
    tree_files: list[dict],
    wheels_only: bool,
) -> dict:
    t0 = time.time()
    if not wheels_only or not any(wheels_dir.glob("*.whl")):
        _pip_download(wheels_dir, pip_extra)
    wheels = _wheel_entries(wheels_dir)

    manifest = {
        "profile": name,
        "platform": platform_tag,
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "builder_python": sys.version.split()[0],
        "builder_platform": platform.platform(),
        "builder": "harness-v1/deploy/bundle/build_bundle.py",
        "install_mode": "offline (pip --no-index --find-links <wheels>)",
        "wheels_dir": wheels_dir.name,
        "requirements": "requirements.txt",
        "components": {"wheels": wheels, "tree": tree_files},
        "totals": {
            "wheels": len(wheels),
            "wheel_bytes": sum(w["size"] for w in wheels),
            "tree_files": len(tree_files),
            "tree_bytes": sum(f["size"] for f in tree_files),
        },
        "elapsed_s": round(time.time() - t0, 1),
    }
    with (BUNDLE / manifest_name).open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)

    lines = [f"{w['sha256']}  {wheels_dir.name}/{w['filename']}" for w in wheels]
    lines += [f"{f['sha256']}  tree/{f['path']}" for f in tree_files]
    with (BUNDLE / checksums_name).open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")

    print(
        "[bundle] %-16s wheels=%2d (%.1f MB) manifest=%s checksums=%s"
        % (name, manifest["totals"]["wheels"], manifest["totals"]["wheel_bytes"] / 1e6,
           manifest_name, checksums_name)
    )
    return manifest


def tree_fingerprint(tree_files: list[dict]) -> str:
    """源码快照指纹：对 (path, sha256) 排序后求 sha256，可用来判断两次构建是否同源。"""
    h = hashlib.sha256()
    for f in sorted(tree_files, key=lambda x: x["path"]):
        h.update(f["path"].encode("utf-8"))
        h.update(b"\0")
        h.update(f["sha256"].encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def write_provenance(results: list[dict], *, full_download: bool,
                     tree_consistent: bool | None = None) -> Path:
    """发布溯源：记录三套 profile 的 wheel 版本/哈希、树指纹与构建环境。

    发布前复核用：拿到包的人可以只看这一个文件，就知道"这一版装的是哪些 wheel、
    源码快照是否与某次构建同源"，而不必解包比对。
    """
    profiles: dict[str, dict] = {}
    for r in results:
        profiles[r["profile"]] = {
            "platform": r["platform"],
            "wheels_dir": r["wheels_dir"],
            "wheels_count": r["totals"]["wheels"],
            "wheels_bytes": r["totals"]["wheel_bytes"],
            "tree_files": r["totals"]["tree_files"],
            "tree_bytes": r["totals"]["tree_bytes"],
            "wheels": [
                {
                    "name": w.get("name"),
                    "version": w.get("version"),
                    "filename": w["filename"],
                    "sha256": w["sha256"],
                    "size": w["size"],
                }
                for w in r["components"]["wheels"]
            ],
        }
    tree = results[0]["components"]["tree"] if results else []
    req = DEPLOY / "requirements-bundle.in"
    doc = {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "builder_python": sys.version.split()[0],
        "builder_platform": platform.platform(),
        "full_download": full_download,
        "install_mode": "offline (pip --no-index --find-links <wheels>)",
        "requirements_sha256": sha256_file(req) if req.is_file() else None,
        "tree_files": len(tree),
        "tree_bytes": sum(f["size"] for f in tree),
        "tree_fingerprint": tree_fingerprint(tree),
        "tree_consistent": tree_consistent,
        "profiles": profiles,
        "rebuild_triggers": [
            "policy/ 或 plugins/ 变更（策略与 L1/L2 行为）",
            "src/、api/、authz/、supply/、context/、eval/、obs/、training/ 任一变更",
            "requirements-bundle.in 变更（需完整 pip download 重建 wheels）",
            "DSH 版本或 Python 小版本变更（影响 wheel tag）",
        ],
    }
    out = BUNDLE / "BUILD-PROVENANCE.json"
    with out.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(doc, fh, ensure_ascii=False, indent=2)
    print(f"[bundle] provenance -> {out.name}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profiles", default="windows,linux")
    ap.add_argument("--linux-pythons", default="311,312")
    ap.add_argument("--wheels-only", action="store_true")
    ap.add_argument("--keep-tree", action="store_true")
    ap.add_argument(
        "--reuse-wheels",
        action="store_true",
        help="重建源码快照但复用已有 wheels（不联网、不重新下载）",
    )
    ap.add_argument(
        "--allow-missing-eval",
        action="store_true",
        help="允许同级 agent-eval-v1/ 缺失（默认 fail-closed：夹具不进包会让装后 gate 用例 skip）",
    )
    args = ap.parse_args(argv)

    profiles = [p.strip() for p in args.profiles.split(",") if p.strip()]
    linux_pys = [p.strip() for p in args.linux_pythons.split(",") if p.strip()]
    t0 = time.time()
    reuse_wheels = args.wheels_only or args.reuse_wheels

    # 源码快照（所有 profile 共用）
    tree = BUNDLE / "tree"
    tree_files: list[dict] = []
    tree_consistent: bool | None = None
    if not args.wheels_only:
        if tree.exists() and not args.keep_tree:
            shutil.rmtree(tree)
        hv = tree / "harness-v1"
        for d in INCLUDE_DIRS:
            src = HARNESS / d
            if not src.is_dir():
                continue
            n = copy_tree(src, hv / d, tree_files, f"harness-v1/{d}")
            print(f"[bundle] tree harness-v1/{d}: {n} files")
        for f in INCLUDE_FILES:
            src = HARNESS / f
            if src.is_file():
                out = hv / f
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, out)
                tree_files.append({"path": f"harness-v1/{f}", "sha256": sha256_file(out),
                                   "size": out.stat().st_size})
        if INCLUDE_DOCS:
            for doc in sorted(HARNESS.glob("*.md")):
                out = hv / doc.name
                shutil.copy2(doc, out)
                tree_files.append({"path": f"harness-v1/{doc.name}",
                                   "sha256": sha256_file(out),
                                   "size": out.stat().st_size})
        # deploy 入口与单元随 tree 一起发：systemd 的 ExecStart 指向
        # app/harness-v1/deploy/serve_api.py，不把 deploy/ 打进 tree 的话
        # 安装后该文件不存在，供应链闸门根本不会运行。
        dep_out = hv / "deploy"
        dep_items = [DEPLOY / rel for rel in DEPLOY_TREE_FILES] + sorted(
            (DEPLOY / "systemd").glob("*")
        )
        dep_copied = 0
        for src in dep_items:
            if not src.is_file():
                continue
            rel = src.relative_to(DEPLOY)
            out = dep_out / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
            tree_files.append({
                "path": f"harness-v1/deploy/{rel.as_posix()}",
                "sha256": sha256_file(out),
                "size": out.stat().st_size,
            })
            dep_copied += 1
        print(f"[bundle] tree harness-v1/deploy: {dep_copied} files")

        # 装后 pytest 引用的小夹具（见 INCLUDE_EXTRA_FILES）
        for rel in INCLUDE_EXTRA_FILES:
            src = HARNESS / rel
            if not src.is_file():
                continue
            out = hv / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
            tree_files.append({
                "path": f"harness-v1/{rel}",
                "sha256": sha256_file(out),
                "size": out.stat().st_size,
            })
        print(f"[bundle] tree harness-v1/<fixtures>: {len(INCLUDE_EXTRA_FILES)} files")

        # 防漂移自检（fail-closed）：运行期目录必须每个都存在且非空。
        # 历史事故：T34 新增 authz/ 未加入 INCLUDE_DIRS，装出来的包 import api.app 直接崩。
        missing = verify_tree(hv)
        if missing:
            print("[bundle] FATAL: runtime dirs missing/empty in tree:", file=sys.stderr)
            for m in missing:
                print(f"  - {m}", file=sys.stderr)
            print("[bundle] add them to RUNTIME_DIRS in build_bundle.py", file=sys.stderr)
            return 2
        print(f"[bundle] runtime dirs self-check: OK ({len(RUNTIME_DIRS)} dirs)")

        for rel in S3_REGRESSION_FILES:
            src = REPO / rel
            if not src.is_file():
                print(f"[bundle] missing required regression input: {rel}", file=sys.stderr)
                return 2
            dest = tree / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest)
            tree_files.append({"path": rel, "sha256": sha256_file(dest), "size": dest.stat().st_size})
        ae = agent_eval_source()
        if ae is None:
            msg = (
                "agent-eval-v1 夹具不存在（$AGENT_EVAL_ROOT 或同级 agent-eval-v1/）："
                "包内会**缺** 110 题题集与两套固定预测集，装后 eval/gate 用例会 skip。"
            )
            if not args.allow_missing_eval:
                print(f"[bundle] FATAL: {msg}", file=sys.stderr)
                print("[bundle] 确要打不含夹具的包：加 --allow-missing-eval", file=sys.stderr)
                return 2
            print(f"[bundle] WARNING: {msg}")
        else:
            # 评测夹具要保留 runs/（gate 的两套固定预测集就在里面）
            n = copy_tree(ae, tree / "agent-eval-v1", tree_files, "agent-eval-v1",
                          exclude=EXCLUDE_NAMES - {"runs"})
            print(f"[bundle] tree agent-eval-v1: {n} files")
        # tree 与工作区一致性（fail-closed）：逐文件比 sha256 + 检查"应进未进"。
        # 历史事故（T41）：4 个文件 stale、1 个新文件缺失，装出来的包行为是旧的。
        tree_files = dedupe_tree(tree_files)
        problems = check_tree_consistency(tree_files)
        if problems:
            print("[bundle] FATAL: tree 与工作区不一致，拒绝产出发布包：", file=sys.stderr)
            for p in problems[:60]:
                print(f"  - {p}", file=sys.stderr)
            if len(problems) > 60:
                print(f"  ... 共 {len(problems)} 项", file=sys.stderr)
            return 2
        tree_consistent = True
        print(f"[bundle] tree consistency: OK ({len(tree_files)} files, "
              f"fingerprint={tree_fingerprint(tree_files)[:12]}…)")

        # 安装期自包含：requirements.txt
        shutil.copy2(DEPLOY / "requirements-bundle.in", BUNDLE / "requirements.txt")
    else:
        m = BUNDLE / "manifest.json"
        if m.is_file():
            tree_files = json.loads(m.read_text(encoding="utf-8"))["components"]["tree"]

    results = []
    if "windows" in profiles:
        results.append(build_profile(
            "windows-x86_64",
            platform_tag="windows-x86_64",
            wheels_dir=BUNDLE / "wheels",
            manifest_name="manifest.json",
            checksums_name="checksums.txt",
            pip_extra=[],
            tree_files=tree_files,
            wheels_only=reuse_wheels,
        ))
    for py in linux_pys:
        results.append(build_profile(
            f"linux-x86_64-cp{py}",
            platform_tag="linux-x86_64",
            wheels_dir=BUNDLE / f"wheels-linux-cp{py}",
            manifest_name=f"manifest-linux-cp{py}.json",
            checksums_name=f"checksums-linux-cp{py}.txt",
            pip_extra=[
                *(f"--platform={p}" for p in LINUX_PLATFORMS),
                "--implementation=cp",
                f"--python-version={py}",
                f"--abi=cp{py}",
            ],
            tree_files=tree_files,
            wheels_only=reuse_wheels,
        ))

    print("[bundle] done in %.1fs" % (time.time() - t0))
    for r in results:
        print("  %-18s %2d wheels  %.1f MB  -> %s"
              % (r["profile"], r["totals"]["wheels"],
                 r["totals"]["wheel_bytes"] / 1e6, r["wheels_dir"]))
    if results:
        write_provenance(results, full_download=not reuse_wheels,
                         tree_consistent=tree_consistent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
