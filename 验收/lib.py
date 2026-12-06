# -*- coding: utf-8 -*-
"""交付验收工具包 · 基础设施（只读、离线、可复算）。

设计原则
--------
1. **只读**：任何必须写盘的脚本，运行前对目标目录做 sha256 快照，运行后逐字节还原；
   全局在结果里记录「还原文件数」与「净变化」。e2e 等可指定输出目录的一律写到
   系统临时目录或 `验收/tmp/`。
2. **不联网、不占 GPU**：所有检查都是本地文件 / 本地进程；不访问 remote / engine 6017。
3. **不采信自我报告**：能重跑的脚本一律重跑；不能重跑的（历史 live 跑）直接读原始
   产物并重算百分比；报告的引用值只用于**比对**，不作为期望来源。
4. **区分 PASS / FAIL / SKIP**：每条检查都记录命令、期望、期望来源（文档+原句）、
   实测、证据路径、耗时。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

KIT = Path(__file__).resolve().parent
ROOT = KIT.parent
TMP = KIT / "tmp"
RESULTS = KIT / "results"
LOGS = RESULTS / "logs"

PASS = "PASS"
FAIL = "FAIL"
SKIP = "SKIP"

REPORT = ROOT / "上线前五项关键工作-执行报告.md"
TRACKER = ROOT / "compliance-v1" / "startup-package-20261130" / "tracker.csv"
GATES = ROOT / "compliance-v1" / "startup-package-20261130" / "gates"
BUNDLE_TREE = ROOT / "harness-v1" / "deploy" / "bundle" / "tree"


# --------------------------------------------------------------------------- #
# 运行外部命令
# --------------------------------------------------------------------------- #
def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "gb18030", "cp936"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def py(*args: str) -> list[str]:
    return [sys.executable, *args]


def clean_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    if extra:
        env.update(extra)
    return env


@dataclass
class RunOut:
    cmd: list[str]
    cwd: str
    rc: int
    out: str
    err: str
    duration: float
    timed_out: bool = False

    @property
    def combined(self) -> str:
        return (self.out or "") + ("\n" + self.err if self.err else "")

    def tail(self, n: int = 2500) -> str:
        text = self.combined.strip()
        return text[-n:]


def run(
    cmd: list[str],
    *,
    cwd: str | Path = ROOT,
    timeout: float = 300,
    env: dict[str, str] | None = None,
    tag: str | None = None,
) -> RunOut:
    started = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=clean_env(env),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
        out, err = _decode(proc.stdout), _decode(proc.stderr)
        rc, timed_out = proc.returncode, False
    except subprocess.TimeoutExpired as exc:
        out = _decode(exc.stdout or b"")
        err = _decode(exc.stderr or b"") + f"\n[TIMEOUT] > {timeout}s"
        rc, timed_out = 124, True
    except FileNotFoundError as exc:
        out, err, rc, timed_out = "", f"[ENOENT] {exc}", 127, False
    dur = round(time.monotonic() - started, 2)
    res = RunOut([str(c) for c in cmd], str(cwd), rc, out, err, dur, timed_out)
    if tag:
        write_log(tag, res)
    return res


def write_log(tag: str, res: RunOut) -> None:
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        body = [
            f"$ ({res.cwd}) {' '.join(res.cmd)}",
            f"# rc={res.rc} duration={res.duration}s timed_out={res.timed_out}",
            "",
            "----- STDOUT -----",
            res.out,
            "----- STDERR -----",
            res.err,
            "",
        ]
        (LOGS / f"{tag}.log").write_text("\n".join(body), encoding="utf-8")
    except Exception:  # 日志失败不影响判定
        pass


# --------------------------------------------------------------------------- #
# 文件工具
# --------------------------------------------------------------------------- #
def read_text(path: str | Path, limit: int | None = None) -> str:
    p = Path(path)
    if not p.is_file():
        return ""
    text = p.read_text(encoding="utf-8", errors="replace")
    if limit is not None:
        return "\n".join(text.splitlines()[:limit])
    return text


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def read_jsonl(path: str | Path) -> list[dict]:
    p = Path(path)
    if not p.is_file():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def sha256_file(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def rel(path: str | Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT)).replace("\\", "/")
    except Exception:
        return str(path)


def evid(path: str | Path) -> str:
    """证据路径：项目内给相对路径，项目外给绝对路径。"""
    s = rel(path)
    return s if not s.startswith("..") and Path(path).exists() else str(path)


def find_first(root: Path, *patterns: str) -> Path | None:
    for pat in patterns:
        hits = sorted(root.glob(pat))
        if hits:
            return hits[0]
    return None


def iter_text_files(root: Path, *, max_size: int = 4_000_000, prune: Iterable[str] = ()) -> Iterable[Path]:
    prune_set = set(prune)
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in prune_set]
        for name in filenames:
            p = Path(dirpath) / name
            try:
                if p.stat().st_size > max_size:
                    continue
            except OSError:
                continue
            yield p


# --------------------------------------------------------------------------- #
# 只读护栏：快照 → 运行 → 逐字节还原
# --------------------------------------------------------------------------- #
@dataclass
class GuardReport:
    paths: list[str] = field(default_factory=list)
    restored: list[str] = field(default_factory=list)
    net_changes: list[str] = field(default_factory=list)
    residual: list[str] = field(default_factory=list)

    @property
    def summary(self) -> str:
        return (
            f"只读护栏：监控 {len(self.paths)} 个路径；"
            f"运行期间被改写并已还原 {len(self.restored)} 个"
            f"（变化 {len(self.net_changes)} 个文件）；还原后残留 {len(self.residual)} 个"
        )


def _manifest(path: Path) -> dict[str, str]:
    if path.is_file():
        return {str(path): sha256_file(path)}
    out: dict[str, str] = {}
    if path.is_dir():
        for p in path.rglob("*"):
            if p.is_file():
                out[str(p)] = sha256_file(p)
    return out


@contextmanager
def protect(paths: Iterable[str | Path]):
    """快照给定文件/目录，yield GuardReport，退出时还原为运行前状态。"""
    backup_root = Path(tempfile.mkdtemp(prefix="verify_guard_"))
    targets = [Path(p) for p in paths]
    manifests: dict[str, dict[str, str]] = {}
    existed: dict[str, bool] = {}
    report = GuardReport(paths=[rel(p) for p in targets])
    try:
        for i, target in enumerate(targets):
            existed[str(target)] = target.exists()
            manifests[str(target)] = _manifest(target)
            if target.exists():
                dst = backup_root / str(i)
                if target.is_dir():
                    shutil.copytree(target, dst, copy_function=shutil.copy2)
                else:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(target, dst)
        yield report
    finally:
        for i, target in enumerate(targets):
            before = manifests.get(str(target), {})
            after = _manifest(target)
            changed = sorted(k for k in before if after.get(k) != before[k])
            added = sorted(k for k in after if k not in before)
            removed = sorted(k for k in before if k not in after)
            dirty = bool(changed or added or removed)
            report.net_changes.extend(rel(x) for x in (changed + added + removed))
            if not dirty:
                continue
            src = backup_root / str(i)
            if existed.get(str(target)):
                report.restored.append(rel(target))
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                    shutil.copytree(src, target, copy_function=shutil.copy2)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, target)
            else:
                report.restored.append(rel(target) + "（新建→删除）")
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                elif target.exists():
                    target.unlink()
            after2 = _manifest(target)
            report.residual.extend(
                rel(k) for k in (set(before) | set(after2)) if before.get(k) != after2.get(k)
            )
        shutil.rmtree(backup_root, ignore_errors=True)


# --------------------------------------------------------------------------- #
# 检查注册表
# --------------------------------------------------------------------------- #
@dataclass
class Check:
    id: str
    title: str
    source: str
    tier: str
    timeout: int
    fn: Any


@dataclass
class CheckResult:
    id: str
    title: str
    source: str
    status: str
    detail: str = ""
    evidence: list[str] = field(default_factory=list)
    command: str = ""
    duration: float = 0.0
    observed: dict[str, Any] = field(default_factory=dict)
    note: str = ""
    guard: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status,
            "detail": self.detail,
            "evidence": self.evidence,
            "expectation_source": self.source,
            "command": self.command,
            "duration_s": self.duration,
            "observed": self.observed,
            "note": self.note,
            "readonly_guard": self.guard,
        }


CHECKS: list[Check] = []
_RESULTS: dict[str, CheckResult] = {}


def register(cid: str, title: str, source: str, *, tier: str = "A", timeout: int = 300):
    def deco(fn):
        CHECKS.append(Check(cid, title, source, tier, timeout, fn))
        return fn

    return deco


def record(res: CheckResult) -> CheckResult:
    _RESULTS[res.id] = res
    return res


def get(cid: str) -> CheckResult | None:
    return _RESULTS.get(cid)


def result(
    cid: str,
    status: str,
    detail: str,
    *,
    evidence: Iterable[str | Path] = (),
    command: str = "",
    observed: dict | None = None,
    note: str = "",
    guard: str = "",
) -> CheckResult:
    chk = next((c for c in CHECKS if c.id == cid), None)
    return CheckResult(
        id=cid,
        title=chk.title if chk else cid,
        source=chk.source if chk else "",
        status=status,
        detail=detail,
        evidence=[evid(p) for p in evidence],
        command=command,
        observed=observed or {},
        note=note,
        guard=guard,
    )


# --------------------------------------------------------------------------- #
# 文本断言小工具
# --------------------------------------------------------------------------- #
def contains_all(text: str, needles: Iterable[str]) -> tuple[bool, list[str]]:
    missing = [n for n in needles if n not in text]
    return (not missing), missing


def pct(text: str, pattern: str) -> float | None:
    m = re.search(pattern, text)
    return float(m.group(1)) if m else None


def num(text: str, pattern: str) -> int | None:
    m = re.search(pattern, text)
    return int(m.group(1)) if m else None


def within(value: float | None, expected: float, tol: float = 0.2) -> bool:
    return value is not None and abs(value - expected) <= tol


def count_table_rows(markdown: str) -> int:
    """统计 markdown 表格数据行（跳过表头与 |---| 分隔行）。"""
    rows = 0
    header_seen = False
    for line in markdown.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            if rows:
                break
            continue
        cells = [c for c in s.strip("|").split("|")]
        if all(re.fullmatch(r"\s*:?-{2,}:?\s*", c or "") for c in cells):
            continue
        if not header_seen:
            header_seen = True
            continue
        if any(c.strip() for c in cells):
            rows += 1
    return rows


def fmt_secs(sec: float) -> str:
    return f"{sec:.1f}s" if sec < 60 else f"{sec/60:.1f}min"


# --------------------------------------------------------------------------- #
# 全局自检：起始快照（用于证明工具本身没改被测树）
# --------------------------------------------------------------------------- #
WATCHED = [
    REPORT,
    TRACKER,
    GATES / "G4-越权测试报告.md",
    GATES / "G5-日志合规抽样报告.md",
    GATES / "G7-标识与注入防护报告.md",
    GATES / "SHA256SUMS.txt",
    ROOT / "s3-eval" / "_e197_v5" / "score" / "strict_loose.md",
    ROOT / "s3-eval" / "_wp10_index" / "score" / "report.md",
    ROOT / "harness-v1" / "_wp2_e193" / "demo-run" / "review.db",
    ROOT / "harness-v1" / "_wp2_e193" / "demo-run" / "audit.jsonl",
]


def start_snapshot() -> dict[str, str]:
    snap: dict[str, str] = {}
    for p in WATCHED:
        if Path(p).is_file():
            snap[str(p)] = sha256_file(p)
    return snap


def end_snapshot(start: dict[str, str]) -> tuple[list[str], list[str]]:
    changed, missing = [], []
    for p, digest in start.items():
        if not Path(p).is_file():
            missing.append(rel(p))
        elif sha256_file(p) != digest:
            changed.append(rel(p))
    return changed, missing


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
