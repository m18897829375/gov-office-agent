"""D3：DSH headless 驱动（唯一启动入口）。

一次 `run()` = 一次 DSH headless 会话：

1. 组装与 `experiments/n-obs/scripts/run_obs.ps1` **逐字段一致**的启动形态
   （exe + `--expose-internals <cli>` + `--profile` + `--json` +
   `--permission-mode workspace-write --approval-policy ask`）；
2. `DSH_HOME` 指向隔离 home（覆盖 `~/.dsh`），`MOE_A3B_API_KEY=local-vllm-none`，
   `ELECTRON_RUN_AS_NODE=1`；同时注入 `GOV_DSH_{REPO,HOME,PYTHON,SESSION_ROOT}`
   （profile 里的 `!!js` 表达式按这几个变量求值，**不读宿主 `DSH_*`**）；
3. prompt 走 stdin（UTF-8，写完关闭），stdout 是 JSONL 事件流，stderr 是诊断日志；
4. 从 stdout 第一行 `{"type":"session","sessionId":…}` 拿会话号，再到
   `session-persistence-jsonl.root` 下 `**/session-<id>/session.v4.jsonl` 全局 glob
   定位原始会话日志（**有 `seq` / `time`(ms)**，可回填耗时），复制进证据目录；
5. 超时到点 `kill()`，`timed_out=true`；**超时不写进任何工具耗时**。

可移植（WP13-B1）：`exe` / `cli` 按「显式参数 → `GOV_DSH_EXE`/`GOV_DSH_CLI`
（兼容旧的 `DSH_EXE`/`DSH_CLI`）→ 标准安装候选」解析，**不写死宿主机用户名**；
`home` / `cwd` / `session_root` 一律仓库相对派生。

落盘（`run_dir` 是**运行根**，例如 `runs/e2e/d3-dsh-001`）：

    <run_dir>/dsh/<task_id>/prompt.txt
    <run_dir>/dsh/<task_id>/events.jsonl
    <run_dir>/dsh/<task_id>/stderr.log
    <run_dir>/dsh/<task_id>/meta.json
    <run_dir>/dsh/<task_id>/session.v4.jsonl   # 定位成功才有；失败不伪造

定位失败时 `session_path=None`，原因写进 `meta.json` 的 `session_locate_error`
（同时回给调用方），**绝不伪造**会话文件。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HOME = ROOT / "dsh" / "dsh-home"
DEFAULT_PROFILE = "biz"
#: 桌面版 / 服务版安装根下的固定相对布局（安装根 → cli.js）。
#: asar 是**归档文件**（不是目录），`Path.is_file()` 看不到里面的路径，所以 CLI 只按
#: 布局派生、不按存在性校验（由 DSH 自己在 stderr 里报错）。
CLI_RELATIVE = (
    Path("resources")
    / "app.asar"
    / "dsh"
    / "node_modules"
    / "@deepseek-ai"
    / "dsh-desktop-host"
    / "lib"
    / "cli.js"
)
#: 可执行文件名候选（Windows 桌面版 / Linux 发行版都试；存在的那个才被选中）。
EXE_NAMES: tuple[str, ...] = (
    "DeepSeek Harness.exe",
    "deepseek-harness",
    "deepseek-harness.exe",
)
#: run_obs.ps1 的 WorkingDirectory（唯一验证过的 cwd；session 目录按它分桶）
DEFAULT_CWD = ROOT.parent
DEFAULT_API_KEY_ENV = "MOE_A3B_API_KEY"
DEFAULT_API_KEY_VALUE = "local-vllm-none"
DEFAULT_PERMISSION_MODE = "workspace-write"
DEFAULT_APPROVAL_POLICY = "ask"
CREATE_NO_WINDOW = 0x08000000
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


# ---------------------------------------------------------------------------
# 安装位置解析（WP13-B1：可移植，不写死用户名）
# ---------------------------------------------------------------------------
def _env_text(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


def _map_text(mapping: Mapping[str, Any], name: str) -> str:
    return str(mapping.get(name) or "").strip()


def _dedupe(paths: Iterable[Path]) -> list[Path]:
    seen: set[str] = set()
    unique: list[Path] = []
    for path in paths:
        key = str(path).lower() if os.name == "nt" else str(path)
        if key in seen:
            continue
        seen.add(key)
        unique.append(path)
    return unique


def _roots_from_install_dir(anchor: Path) -> list[Path]:
    """把 `DSH_INSTALL_DIR`（`<root>/resources/app.asar/dsh/...`）还原成安装根。"""
    parts = list(anchor.parts)
    for index, part in enumerate(parts):
        if part.lower().endswith("app.asar"):
            if index >= 1 and parts[index - 1].lower() == "resources":
                return [Path(*parts[: index - 1])]
            return [Path(*parts[:index])]
    return []


def install_roots() -> list[Path]:
    """候选安装根：环境变量派生在前，标准安装位置在后（**无硬编码用户名**）。"""
    roots: list[Path] = []
    local_app_data = _env_text("LOCALAPPDATA")
    if local_app_data:
        roots.append(Path(local_app_data) / "Programs" / "DeepSeek Harness")
    for name in ("ProgramFiles", "ProgramFiles(x86)"):
        value = _env_text(name)
        if value:
            roots.append(Path(value) / "DeepSeek Harness")
    anchor = _env_text("DSH_INSTALL_DIR")
    if anchor:
        roots.extend(_roots_from_install_dir(Path(anchor)))
    roots.extend(
        [
            Path("/opt/deepseek-harness"),
            Path("/usr/lib/deepseek-harness"),
            Path.home() / ".local" / "share" / "deepseek-harness",
        ]
    )
    return _dedupe(roots)


def exe_candidates() -> list[Path]:
    return _dedupe(
        root / name for root in install_roots() for name in EXE_NAMES
    )


def cli_candidates(exe: str | Path | None = None) -> list[Path]:
    paths: list[Path] = []
    if exe:
        paths.append(Path(exe).parent / CLI_RELATIVE)
    paths.extend(root / CLI_RELATIVE for root in install_roots())
    return _dedupe(paths)


def _first_existing(paths: Iterable[Path]) -> Path | None:
    for path in paths:
        try:
            if path.is_file():
                return path
        except OSError:  # pragma: no cover - 无权限等极端情况按不存在处理
            continue
    return None


def resolve_exe(explicit: str | Path | None = None) -> tuple[Path | None, str]:
    """解析 DSH 可执行文件；返回 `(exe, error)`。

    优先级：显式参数 → `GOV_DSH_EXE` → `DSH_EXE`（旧名兼容）→ 标准安装候选。
    都找不到时 `exe` 为 `None`、`error` 是可操作错误（列出试过的路径与要设的变量）；
    `run()` 会把它当作启动失败写进证据，**不猜、不回落到别的程序**。
    """
    if explicit:
        return Path(explicit), ""
    for name in ("GOV_DSH_EXE", "DSH_EXE"):
        value = _env_text(name)
        if value:
            return Path(value), ""
    candidates = exe_candidates()
    found = _first_existing(candidates)
    if found is not None:
        return found, ""
    tried = ", ".join(str(path) for path in candidates) or "(no candidate)"
    return None, (
        "DSH executable not found: set GOV_DSH_EXE (or DSH_EXE) to the "
        f"DeepSeek Harness executable; tried: {tried}"
    )


def resolve_cli(
    explicit: str | Path | None = None, *, exe: str | Path | None = None
) -> Path:
    """解析 `cli.js`：显式 → `GOV_DSH_CLI` → `DSH_CLI` → 由安装根派生。

    asar 内的路径用 `Path.is_file()` 看不到，所以**不做存在性筛**：取从 exe 安装根
    派生的第一个候选；错路径由 DSH 自己在 stderr 报错（可读，不静默）。
    """
    if explicit:
        return Path(explicit)
    for name in ("GOV_DSH_CLI", "DSH_CLI"):
        value = _env_text(name)
        if value:
            return Path(value)
    candidates = cli_candidates(exe)
    return _first_existing(candidates) or candidates[0]


def resolve_profile(explicit: str | None = None) -> str:
    """解析 profile **名**：显式 → `GOV_DSH_PROFILE` → `DSH_PROFILE`（旧名）→ `biz`。

    只接受“裸名字”（不含路径分隔符/盘符）：`deploy/gov.env.example` 里的
    `GOV_DSH_PROFILE` 是**供应链闸门的 patch 文件路径**（既有语义），把路径当 profile
    名会让 DSH 报 `profile ... does not exist`。裸 `DSH_PROFILE` 是宿主运行时自己的
    变量（桌面版是 `desktop`），仅作最后兜底、且同样只认裸名字。
    """
    if explicit:
        return str(explicit)
    for name in ("GOV_DSH_PROFILE", "DSH_PROFILE"):
        value = _env_text(name)
        if value and not re.search(r"[\\/:]", value):
            return value
    return DEFAULT_PROFILE


def default_exe() -> Path:
    """`DEFAULT_EXE` 的值：env → 已安装候选 → 第一个候选（**不抛异常**）。"""
    resolved, _error = resolve_exe()
    if resolved is not None:
        return resolved
    candidates = exe_candidates()
    return candidates[0] if candidates else Path(EXE_NAMES[0])


def default_cli() -> Path:
    """`DEFAULT_CLI` 的值：env → 由 exe 安装根派生。"""
    return resolve_cli(exe=default_exe())


def __getattr__(name: str) -> Any:
    """`DEFAULT_EXE` / `DEFAULT_CLI` 是**动态**属性：每次访问都重新按 env 解析。

    这样 `monkeypatch.setenv("GOV_DSH_EXE", …)` 之后 `run_task.DEFAULT_EXE` 立刻生效，
    不必 reload 模块；`run()` 内部也走同一套 `resolve_*`。
    """
    if name == "DEFAULT_EXE":
        return default_exe()
    if name == "DEFAULT_CLI":
        return default_cli()
    raise AttributeError(name)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def safe_name(value: str) -> str:
    """把 task_id/标签压成可做目录名的字符串（保留 `-`/`.`/`_`）。"""
    name = _SAFE.sub("-", str(value or "").strip()).strip("-.")
    return name or "run"


def parse_events(text: str) -> tuple[list[dict[str, Any]], int]:
    """把 `--json` 的 stdout 切成事件对象；返回 `(events, 非空行数)`。

    非 JSON 行（例如 Electron 的杂项输出）**不 Event**、不崩，但计入行数，
    这样 `event_lines` 与 `events` 的差额本身也是证据（`--json` 口径是否丢事件）。
    """
    events: list[dict[str, Any]] = []
    lines = 0
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        lines += 1
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
    return events, lines


def read_events(path: str | Path) -> list[dict[str, Any]]:
    """读回 `events.jsonl`（每行一个事件对象；非法行跳过）。"""
    target = Path(path)
    if not target.is_file():
        return []
    events: list[dict[str, Any]] = []
    for raw in target.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            parsed = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            events.append(parsed)
    return events


def session_id_of(events: Iterable[Mapping[str, Any]]) -> str:
    """第一个 `{"type":"session","sessionId":…}` 事件里的会话号。"""
    for event in events:
        if str(event.get("type")) == "session":
            return str(event.get("sessionId") or "")
    return ""


def event_type_counts(events: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for event in events:
        key = str(event.get("type") or "unknown")
        counts[key] = counts.get(key, 0) + 1
    return counts


def count_tool_calls(events: Iterable[Mapping[str, Any]]) -> int:
    """`tool_calls` 口径 = `--json` 里 `type=="tool_call"` 的事件数。"""
    return sum(1 for event in events if str(event.get("type")) == "tool_call")


def profile_session_root(profile_dir: str | Path) -> Path | None:
    """从 profile 的 `cordis.patch.yml` 里读 `session-persistence-jsonl.root`。

    只做**窄**解析（不引 YAML 依赖）：找到 `id: session-persistence-jsonl` 之后的
    第一个 `root:` 标量。`!!js` 表达式（WP13-B1 的可移植写法）由 DSH Loader 求值，
    Python 侧**不猜**——返回 None，调用方按 `resolve_session_root()` 的顺序回落。
    """
    patch = Path(profile_dir) / "cordis.patch.yml"
    if not patch.is_file():
        return None
    text = patch.read_text(encoding="utf-8")
    match = re.search(
        r"id:\s*session-persistence-jsonl\b([\s\S]{0,800}?)\broot:\s*([^\r\n]+)",
        text,
    )
    if not match:
        return None
    raw = match.group(2).strip().strip("'\"")
    if not raw or raw.startswith("!!js") or raw.startswith("!js"):
        return None
    return Path(raw)


def resolve_session_root(
    home: str | Path,
    profile_name: str = DEFAULT_PROFILE,
    session_root: str | Path | None = None,
) -> Path:
    """会话 JSONL 根的唯一口径：显式参数 → `GOV_DSH_SESSION_ROOT` → profile 字面
    `root` → `<home>/sessions`。

    优先级是**启动器与 profile 共同遵守**的：`run()` 会把这里算出的绝对路径作为
    `GOV_DSH_SESSION_ROOT` 注入 DSH 子进程，profile 的 `!!js` 表达式原样取它，
    因此「DSH 写会话的位置」与「run_task 定位会话的位置」必然同一个目录。
    """
    if session_root:
        return Path(session_root)
    explicit = _env_text("GOV_DSH_SESSION_ROOT")
    if explicit:
        return Path(explicit)
    from_profile = profile_session_root(Path(home) / "profiles" / str(profile_name))
    if from_profile is not None:
        return from_profile
    return Path(home) / "sessions"


def find_session_file(
    session_root: str | Path, session_id: str
) -> tuple[Path | None, str]:
    """在 session root 下全局 glob `**/session-<id>/session.v4.jsonl`。

    - 恰好 1 个命中 → `(path, "")`；
    - 0 个 → `(None, reason)`；
    - 多个 → `(None, reason)`（**不赌**，宁可显式失败）。
    """
    if not session_id:
        return None, "no sessionId in --json stream"
    sid = session_id if session_id.startswith("session-") else f"session-{session_id}"
    root = Path(session_root)
    if not root.is_dir():
        return None, f"session root not found: {root}"
    matches = sorted(root.glob(f"**/{sid}/session.v4.jsonl"))
    if len(matches) == 1:
        return matches[0], ""
    if not matches:
        return None, f"no session.v4.jsonl for {sid} under {root}"
    listed = "; ".join(str(path) for path in matches[:5])
    return None, f"ambiguous session file for {sid} under {root}: {len(matches)} matches ({listed})"


# ---------------------------------------------------------------------------
# 启动形态
# ---------------------------------------------------------------------------
def build_command(
    *,
    exe: str | Path,
    cli: str | Path,
    profile: str,
    permission_mode: str = DEFAULT_PERMISSION_MODE,
    approval_policy: str = DEFAULT_APPROVAL_POLICY,
) -> list[str]:
    """与 `run_obs.ps1` 逐参数一致（列表形态由 Windows 自己加引号）。"""
    return [
        str(exe),
        "--expose-internals",
        str(cli),
        "--profile",
        str(profile),
        "--json",
        "--permission-mode",
        str(permission_mode),
        "--approval-policy",
        str(approval_policy),
    ]


def build_env(
    *,
    dsh_home: str | Path,
    extra_env: Mapping[str, Any] | None = None,
    base_env: Mapping[str, str] | None = None,
    repo: str | Path | None = None,
    python: str | Path | None = None,
    session_root: str | Path | None = None,
) -> dict[str, str]:
    """子进程环境：隔离 home + 固定 API key + `ELECTRON_RUN_AS_NODE=1` + 覆盖项。

    额外注入 profile 用的 `GOV_DSH_*`（`REPO` / `HOME` / `PYTHON` / `SESSION_ROOT`）：
    profile 的 `!!js` 表达式只读这几个变量，**不读宿主 `DSH_HOME` / `DSH_PROFILE`**
    （那两个是宿主 DSH 自己的运行时变量，不能拿来当业务 home/profile）。
    `extra_env` 优先级最高（调用方/测试可逐项覆盖）。
    """
    env = dict(base_env if base_env is not None else os.environ)
    env["DSH_HOME"] = str(dsh_home)
    env[DEFAULT_API_KEY_ENV] = DEFAULT_API_KEY_VALUE
    env["ELECTRON_RUN_AS_NODE"] = "1"
    # 离线：显式清掉遥测地址（run_obs.ps1 的同一处理）。
    env.pop("DSH_TELEMETRY_OTLP_URL", None)
    env["GOV_DSH_HOME"] = str(dsh_home)
    env["GOV_DSH_REPO"] = str(repo or _map_text(env, "GOV_DSH_REPO") or ROOT)
    env["GOV_DSH_PYTHON"] = str(
        python or _map_text(env, "GOV_DSH_PYTHON") or sys.executable or "python"
    )
    env["GOV_DSH_SESSION_ROOT"] = str(
        session_root
        or _map_text(env, "GOV_DSH_SESSION_ROOT")
        or (Path(dsh_home) / "sessions")
    )
    for key, value in dict(extra_env or {}).items():
        if value is None:
            env.pop(str(key), None)
        else:
            env[str(key)] = str(value)
    return env


# ---------------------------------------------------------------------------
# 子进程 seam（单测可替换：`run_task._execute = fake`）
# ---------------------------------------------------------------------------
def _execute(
    command: list[str],
    *,
    cwd: str | Path,
    env: Mapping[str, str],
    prompt_bytes: bytes,
    timeout_s: float,
) -> tuple[bytes, bytes, int, bool, str, float]:
    """跑一次子进程：返回 `(stdout, stderr, returncode, timed_out, launch_error, elapsed_s)`。

    **超时语义**：到点 `kill()`，`timed_out=True`；调用方必须把超时与工具耗时彻底分开
    （`run()` 只把 `elapsed_s` 记在本次会话上，不写进任何工具/设备耗时）。
    """
    exe_path = Path(command[0])
    started = time.monotonic()
    if not exe_path.is_file():
        return b"", b"", -1, False, f"DSH exe not found: {exe_path}", 0.0
    creationflags = CREATE_NO_WINDOW if os.name == "nt" else 0
    try:
        proc = subprocess.Popen(  # noqa: S603 - 命令来自本模块常量/调用方显式传入
            command,
            cwd=str(cwd),
            env=dict(env),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=creationflags,
        )
    except OSError as exc:  # 启动失败也要留证据
        return b"", b"", -1, False, f"{type(exc).__name__}: {exc}", round(
            time.monotonic() - started, 3
        )
    timed_out = False
    try:
        stdout_bytes, stderr_bytes = proc.communicate(input=prompt_bytes, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            proc.kill()
        except OSError:  # pragma: no cover - 已被系统回收
            pass
        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - 极端兜底
            stdout_bytes, stderr_bytes = b"", b""
    return (
        stdout_bytes or b"",
        stderr_bytes or b"",
        int(proc.returncode if proc.returncode is not None else -1),
        timed_out,
        "",
        round(time.monotonic() - started, 3),
    )


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def run(
    prompt: str,
    *,
    run_dir: str | Path,
    task_id: str,
    timeout_s: float = 180,
    extra_env: Mapping[str, Any] | None = None,
    meta_extra: Mapping[str, Any] | None = None,
    profile: str | None = None,
    dsh_home: str | Path | None = None,
    exe: str | Path | None = None,
    cli: str | Path | None = None,
    cwd: str | Path | None = None,
    session_root: str | Path | None = None,
    permission_mode: str = DEFAULT_PERMISSION_MODE,
    approval_policy: str = DEFAULT_APPROVAL_POLICY,
) -> dict[str, Any]:
    """跑一次 DSH headless；返回证据字典（见模块 docstring）。

    `task_id` 是**本次运行的标签**（用于证据目录名），不是业务 task_id —— 业务
    task_id 由 MCP 在会话里创建，事后从 `tool_result` 解析。
    """
    prompt_text = str(prompt or "")
    if not prompt_text.strip():
        raise ValueError("prompt must be a non-empty string")
    timeout = float(timeout_s)
    if timeout <= 0:
        raise ValueError("timeout_s must be > 0")

    label = safe_name(task_id)
    out_root = Path(run_dir)
    work = out_root / "dsh" / label
    work.mkdir(parents=True, exist_ok=True)
    prompt_path = work / "prompt.txt"
    events_path = work / "events.jsonl"
    stderr_path = work / "stderr.log"
    session_copy = work / "session.v4.jsonl"
    meta_path = work / "meta.json"

    prompt_bytes = prompt_text.encode("utf-8")
    prompt_path.write_bytes(prompt_bytes)

    # WP8（e199）：`dsh_home` 可能是相对路径（`--dsh-home dsh/dsh-home`）。DSH 子进程
    # 的 cwd 是 `DEFAULT_CWD`（workspace 根），相对 DSH_HOME 会被解析到错误目录并报
    # `profile "biz" does not exist`。这里统一按**调用方 cwd** 解析成绝对路径，
    # 保证 `DSH_HOME` 与 session 目录定位用的是同一个绝对根。
    home = Path(dsh_home or _env_text("GOV_DSH_HOME") or DEFAULT_HOME)
    if not home.is_absolute():
        home = (Path.cwd() / home).resolve()
    profile_name = resolve_profile(profile)
    exe_path, exe_error = resolve_exe(exe)
    if exe_path is None:
        # 解析不到安装位置：仍走 `_execute`（它在 `is_file()` 处停下、返回 launch_error），
        # 「找不到本体」与「exe 路径写错」共用同一条证据路径；可操作错误在下面补全。
        candidates = exe_candidates()
        exe_path = candidates[0] if candidates else Path(EXE_NAMES[0])
    cli_path = resolve_cli(cli, exe=exe_path)
    work_cwd = Path(cwd or os.environ.get("DSH_CWD") or DEFAULT_CWD)
    # 调用方在 `extra_env` 里给了 `GOV_DSH_SESSION_ROOT` 也要参与定位，否则
    # 「DSH 写到 extra_env 指定的目录」与「run_task 去 home/sessions 找」会分叉。
    session_root_path = resolve_session_root(
        home, profile_name, session_root or (extra_env or {}).get("GOV_DSH_SESSION_ROOT")
    )

    command = build_command(
        exe=exe_path,
        cli=cli_path,
        profile=profile_name,
        permission_mode=permission_mode,
        approval_policy=approval_policy,
    )
    env = build_env(
        dsh_home=home, extra_env=extra_env, session_root=session_root_path
    )

    started_at = datetime.now().astimezone().isoformat(timespec="seconds")
    (
        stdout_bytes,
        stderr_bytes,
        returncode,
        timed_out,
        launch_error,
        elapsed,
    ) = _execute(
        command,
        cwd=work_cwd,
        env=env,
        prompt_bytes=prompt_bytes,
        timeout_s=timeout,
    )
    if exe_error and launch_error:
        # 比 `_execute` 的“exe not found: <path>”更可操作：说清该设哪个变量、试过哪些路径。
        launch_error = exe_error
    stdout_text = stdout_bytes.decode("utf-8", errors="replace")
    stderr_text = stderr_bytes.decode("utf-8", errors="replace")
    events_path.write_bytes(stdout_bytes)
    stderr_path.write_bytes(stderr_bytes)

    events, event_lines = parse_events(stdout_text)
    session_id = session_id_of(events)
    tool_calls = count_tool_calls(events)

    locate_error = ""
    source_session: Path | None = None
    session_path: str | None = None
    if launch_error:
        locate_error = f"launch failed: {launch_error}"
    elif not session_id:
        locate_error = "no sessionId event in --json stream"
    else:
        source_session, locate_error = find_session_file(session_root_path, session_id)
        if source_session is not None:
            try:
                shutil.copyfile(source_session, session_copy)
                session_path = str(session_copy)
            except OSError as exc:
                locate_error = f"session file copy failed: {type(exc).__name__}: {exc}"

    meta: dict[str, Any] = {
        "task_id": str(task_id),
        "run_dir": str(out_root),
        "started_at": started_at,
        "elapsed_s": elapsed,
        "timeout_s": timeout,
        "timed_out": timed_out,
        "exit_code": int(returncode),
        "launch_error": launch_error or None,
        "profile": profile_name,
        "dsh_home": str(home),
        "dsh_exe": str(exe_path) if exe_path else None,
        "dsh_cli": str(cli_path),
        "dsh_exe_error": exe_error or None,
        "cwd": str(work_cwd),
        "permission_mode": permission_mode,
        "approval_policy": approval_policy,
        "session_root": str(session_root_path),
        "gov_dsh": {
            "repo": env.get("GOV_DSH_REPO"),
            "home": env.get("GOV_DSH_HOME"),
            "python": env.get("GOV_DSH_PYTHON"),
            "session_root": env.get("GOV_DSH_SESSION_ROOT"),
        },
        "session_id": session_id or None,
        "session_source_path": str(source_session) if source_session else None,
        "session_path": session_path,
        "session_locate_error": locate_error or None,
        "event_lines": event_lines,
        "events": len(events),
        "event_types": event_type_counts(events),
        "tool_calls": tool_calls,
        "stderr_bytes": len(stderr_bytes),
        "prompt_path": str(prompt_path),
        "prompt_sha256": _digest(prompt_text),
        "events_path": str(events_path),
        "stderr_path": str(stderr_path),
        "env_keys": sorted(
            key
            for key in env
            if key.startswith(("DSH_", "GOV_", "BIZ_", "MOE_"))
        ),
    }
    for key, value in dict(meta_extra or {}).items():
        meta.setdefault(str(key), value)
    meta_path.write_text(
        json.dumps(meta, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )

    return {
        "exit_code": meta["exit_code"],
        "timed_out": timed_out,
        "elapsed_s": elapsed,
        "session_id": session_id or None,
        "events_path": str(events_path),
        "session_path": session_path,
        "events": events,
        "tool_calls": tool_calls,
        "stderr_path": str(stderr_path),
        "prompt_path": str(prompt_path),
        "meta_path": str(meta_path),
        "event_lines": event_lines,
        "meta": meta,
        "launch_error": launch_error or None,
        "session_locate_error": locate_error or None,
        "stderr_tail": stderr_text[-4000:],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="D3 DSH headless 驱动（单次会话）")
    parser.add_argument("--prompt-file", required=True)
    parser.add_argument("--run-dir", required=True)
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    parser.add_argument("--dsh-home", default=str(DEFAULT_HOME))
    parser.add_argument(
        "--exe", default=None, help="DSH 可执行文件（缺省按 GOV_DSH_EXE/标准安装位置解析）"
    )
    parser.add_argument(
        "--cli", default=None, help="cli.js（缺省按 GOV_DSH_CLI/安装根布局派生）"
    )
    parser.add_argument("--json-out", default="")
    args = parser.parse_args(argv)

    prompt_path = Path(args.prompt_file)
    if not prompt_path.is_file():
        print(f"[dsh] prompt file not found: {prompt_path}", file=sys.stderr)
        return 2
    result = run(
        prompt_path.read_text(encoding="utf-8"),
        run_dir=args.run_dir,
        task_id=args.task_id,
        timeout_s=args.timeout,
        profile=args.profile,
        dsh_home=args.dsh_home,
        exe=args.exe,
        cli=args.cli,
    )
    payload = {key: value for key, value in result.items() if key not in ("events", "meta")}
    payload["meta_path"] = result["meta_path"]
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(text + "\n", encoding="utf-8")
    print(text)
    if result["launch_error"]:
        return 2
    if result["timed_out"]:
        return 124
    return 0 if result["exit_code"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CLI_RELATIVE",
    "DEFAULT_APPROVAL_POLICY",
    "DEFAULT_CLI",
    "DEFAULT_CWD",
    "DEFAULT_EXE",
    "DEFAULT_HOME",
    "DEFAULT_PERMISSION_MODE",
    "DEFAULT_PROFILE",
    "EXE_NAMES",
    "ROOT",
    "_execute",
    "build_command",
    "build_env",
    "cli_candidates",
    "count_tool_calls",
    "default_cli",
    "default_exe",
    "event_type_counts",
    "exe_candidates",
    "find_session_file",
    "install_roots",
    "main",
    "parse_events",
    "profile_session_root",
    "read_events",
    "resolve_cli",
    "resolve_exe",
    "resolve_profile",
    "resolve_session_root",
    "run",
    "safe_name",
    "session_id_of",
]
