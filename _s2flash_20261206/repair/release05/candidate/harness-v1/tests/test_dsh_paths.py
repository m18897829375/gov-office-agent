"""WP13-B1：DSH 路径 / profile 可移植化（`GOV_DSH_*` 口径）的回归测试。

锁定的五件事：

1. **profile 无宿主机绝对路径**：`dsh/profile/cordis.patch.yml` 与 `dsh-home` 副本都
   不含用户名 / 盘符前缀，且运行期路径是 `!!js process.env.GOV_DSH_*` 表达式；
2. **模板与 home 副本逐字节一致**（`setup_home` 的复制机制不被渲染破坏）；
3. **exe / cli 解析**：显式 → `GOV_DSH_EXE`/`GOV_DSH_CLI` → `DSH_EXE`/`DSH_CLI`
   （旧名兼容）→ 标准安装候选；解析不到时给可操作的错误；`DEFAULT_EXE`/`DEFAULT_CLI`
   随 env 变化；
4. **`build_env` 注入 `GOV_DSH_{REPO,HOME,PYTHON,SESSION_ROOT}`**，且 session root 与
   `run()` 定位会话用的是**同一个绝对路径**；
5. **`setup_home` 在临时 home 能生成并通过 `--check`**（`--json` 可用、漂移可检测），
   当前仓库 home 也无漂移。

这些用例只读仓库文件与临时目录，不启动 DSH、不真跑模型。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

# `dsh/` 不在离线部署包里（打包属 SA-2B2）：包内跑测试时跳过，而不是伪造通过。
setup_home = pytest.importorskip(
    "dsh.setup_home", reason="dsh/ 不在离线包内（SA-2B2 负责打包）"
)
run_task = pytest.importorskip("dsh.run_task", reason="dsh/ 不在离线包内")

ROOT = Path(setup_home.ROOT)
PROFILE_DIR = ROOT / "dsh" / "profile"
TEMPLATE = PROFILE_DIR / "cordis.patch.yml"
HOME_PATCH = setup_home.DEFAULT_HOME / "profiles" / "biz" / "cordis.patch.yml"

#: 任何“盘符 + 斜杠”的绝对路径写法（`C:/…` 或 `C:\…`）；`http://` 不算（前面必须是
#: 行首、空白或引号，且盘符只有**一个**字母）。
_DRIVE_PATH = re.compile(r"(?:^|[\s\"'(])[A-Za-z]:[\\/]", re.MULTILINE)


# ---------------------------------------------------------------------------
# 1. profile 里没有宿主机绝对路径
# ---------------------------------------------------------------------------
def test_profile_has_no_host_absolute_path() -> None:
    for path in (TEMPLATE, HOME_PATCH, PROFILE_DIR / "cordis.patch.yml"):
        if not path.exists():  # pragma: no cover - cordis.yml 不是模板的一部分
            continue
        text = path.read_text(encoding="utf-8")
        assert "Users" not in text, f"{path} 仍含宿主机用户名"
        assert "/home/" not in text, f"{path} 仍含 Linux 家目录绝对路径"
        assert not _DRIVE_PATH.search(text), f"{path} 仍含盘符绝对路径"


def test_profile_paths_are_gov_dsh_expressions() -> None:
    text = TEMPLATE.read_text(encoding="utf-8")
    # session root：GOV_DSH_SESSION_ROOT，缺省由 GOV_DSH_HOME 派生
    assert (
        "root: !!js process.env.GOV_DSH_SESSION_ROOT ?? "
        "(process.env.GOV_DSH_HOME || 'dsh/dsh-home') + '/sessions'"
    ) in text
    # MCP：command / args / cwd 全部 env 表达式
    assert "command: !!js process.env.GOV_DSH_PYTHON ?? 'python'" in text
    assert "(process.env.GOV_DSH_REPO || '.') + '/mcp/business_server.py'" in text
    assert "cwd: !!js process.env.GOV_DSH_REPO ?? '.'" in text
    # 业务 env 的默认值也从仓库根派生（不再写死 runs/ 绝对路径）
    assert "(process.env.GOV_DSH_REPO || '.') + '/runs/business-mcp'" in text
    # 明确不要再读宿主 DSH_HOME / DSH_PROFILE
    assert "process.env.DSH_HOME" not in text
    assert "process.env.DSH_PROFILE" not in text


def test_profile_template_and_home_copy_identical() -> None:
    assert HOME_PATCH.is_file()
    assert TEMPLATE.read_bytes() == HOME_PATCH.read_bytes()
    assert setup_home.sha256_file(TEMPLATE) == setup_home.sha256_file(HOME_PATCH)


# ---------------------------------------------------------------------------
# 2. run_task：exe / cli 解析顺序与错误信息
# ---------------------------------------------------------------------------
def test_run_task_default_exe_cli_follow_env(monkeypatch, tmp_path) -> None:
    exe = tmp_path / "dsh.exe"
    cli = tmp_path / "cli.js"
    monkeypatch.setenv("GOV_DSH_EXE", str(exe))
    monkeypatch.setenv("GOV_DSH_CLI", str(cli))
    monkeypatch.delenv("DSH_EXE", raising=False)
    monkeypatch.delenv("DSH_CLI", raising=False)

    assert run_task.DEFAULT_EXE == exe
    assert run_task.DEFAULT_CLI == cli
    assert run_task.resolve_exe() == (exe, "")
    assert run_task.resolve_cli() == cli


def test_run_task_exe_cli_legacy_env_and_explicit(monkeypatch, tmp_path) -> None:
    legacy_exe = tmp_path / "legacy.exe"
    legacy_cli = tmp_path / "legacy.js"
    monkeypatch.delenv("GOV_DSH_EXE", raising=False)
    monkeypatch.delenv("GOV_DSH_CLI", raising=False)
    monkeypatch.setenv("DSH_EXE", str(legacy_exe))
    monkeypatch.setenv("DSH_CLI", str(legacy_cli))
    assert run_task.resolve_exe() == (legacy_exe, "")
    assert run_task.resolve_cli() == legacy_cli

    # 显式参数优先级最高
    explicit_exe = tmp_path / "explicit.exe"
    explicit_cli = tmp_path / "explicit.js"
    assert run_task.resolve_exe(explicit_exe) == (explicit_exe, "")
    assert run_task.resolve_cli(explicit_cli) == explicit_cli

    # cli 缺省时由 exe 的安装根布局派生（asar 内路径不做存在性校验）
    monkeypatch.delenv("GOV_DSH_CLI", raising=False)
    monkeypatch.delenv("DSH_CLI", raising=False)
    derived = run_task.resolve_cli(exe=tmp_path / "DeepSeek Harness.exe")
    assert derived == tmp_path / run_task.CLI_RELATIVE
    assert run_task.CLI_RELATIVE.as_posix().endswith("dsh-desktop-host/lib/cli.js")


def test_resolve_profile_ignores_path_like_values(monkeypatch) -> None:
    """profile 名只认“裸名字”：供应链闸门的 `GOV_DSH_PROFILE=<patch 路径>` 不能被当名字。"""
    monkeypatch.delenv("GOV_DSH_PROFILE", raising=False)
    monkeypatch.delenv("DSH_PROFILE", raising=False)
    assert run_task.resolve_profile() == "biz"
    assert run_task.resolve_profile("custom") == "custom"

    monkeypatch.setenv("GOV_DSH_PROFILE", "/etc/gov/profiles/m2-closed/cordis.patch.yml")
    assert run_task.resolve_profile() == "biz"
    monkeypatch.setenv("GOV_DSH_PROFILE", "biz-2")
    assert run_task.resolve_profile() == "biz-2"

    # 旧名 `DSH_PROFILE` 仅作最后兜底（宿主变量；显式/GOV_DSH_PROFILE 优先）
    monkeypatch.delenv("GOV_DSH_PROFILE", raising=False)
    monkeypatch.setenv("DSH_PROFILE", "desktop")
    assert run_task.resolve_profile() == "desktop"


def test_run_task_exe_error_is_actionable(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("GOV_DSH_EXE", raising=False)
    monkeypatch.delenv("DSH_EXE", raising=False)
    monkeypatch.setattr(run_task, "exe_candidates", lambda: [])

    exe, error = run_task.resolve_exe()
    assert exe is None
    assert "DSH executable not found" in error
    assert "GOV_DSH_EXE" in error and "DSH_EXE" in error

    # 解析不到时不 spawn，但仍把证据落盘（exit_code=-1、launch_error 可读）。
    result = run_task.run(
        "path-portability", run_dir=tmp_path / "run", task_id="no-exe", dsh_home=tmp_path
    )
    assert result["exit_code"] == -1
    assert result["launch_error"] and "GOV_DSH_EXE" in result["launch_error"]
    assert Path(result["meta_path"]).is_file()
    meta = json.loads(Path(result["meta_path"]).read_text(encoding="utf-8"))
    assert meta["dsh_exe_error"] and "GOV_DSH_EXE" in meta["dsh_exe_error"]
    assert result["session_path"] is None
    assert "launch failed" in (result["session_locate_error"] or "")


def test_run_task_install_candidates_are_env_derived(monkeypatch, tmp_path) -> None:
    source = Path(run_task.__file__).read_text(encoding="utf-8")
    assert "C:\\Users" not in source and "Users\\" not in source

    local = tmp_path / "LocalAppData"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    roots = run_task.install_roots()
    assert local / "Programs" / "DeepSeek Harness" in roots
    # Linux 标准位置也在候选里（换机可用）
    assert Path("/opt/deepseek-harness") in roots

    # 宿主 DSH_INSTALL_DIR 是可用的安装锚点：`<root>/resources/app.asar/...` → `<root>`
    install = tmp_path / "install"
    anchor = (
        install
        / "resources"
        / "app.asar"
        / "dsh"
        / "node_modules"
        / "@deepseek-ai"
        / "dsh"
    )
    monkeypatch.setenv("DSH_INSTALL_DIR", str(anchor))
    assert install in run_task.install_roots()
    assert install / run_task.CLI_RELATIVE in run_task.cli_candidates()


# ---------------------------------------------------------------------------
# 3. run_task：session root 的唯一口径 + GOV_DSH_* 注入
# ---------------------------------------------------------------------------
def test_resolve_session_root_precedence(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("GOV_DSH_SESSION_ROOT", raising=False)
    home = tmp_path / "home"
    profile = home / "profiles" / "biz"
    profile.mkdir(parents=True)

    # 没 profile 文件 → <home>/sessions
    assert run_task.resolve_session_root(home) == home / "sessions"

    # profile 里的**字面** root 优先于 <home>/sessions
    profile.joinpath("cordis.patch.yml").write_text(
        "- id: session-persistence-jsonl\n  config:\n    root: D:/literal/sessions\n",
        encoding="utf-8",
    )
    assert run_task.resolve_session_root(home) == Path("D:/literal/sessions")

    # `!!js` 表达式 Python 侧不猜（返回 None），按 GOV_DSH_SESSION_ROOT / home 回落
    profile.joinpath("cordis.patch.yml").write_text(
        "- id: session-persistence-jsonl\n"
        "  config:\n"
        "    root: !!js process.env.GOV_DSH_SESSION_ROOT ?? '/x/sessions'\n",
        encoding="utf-8",
    )
    assert run_task.profile_session_root(profile) is None
    assert run_task.resolve_session_root(home) == home / "sessions"

    # env 覆盖 profile / home
    env_root = tmp_path / "env-sessions"
    monkeypatch.setenv("GOV_DSH_SESSION_ROOT", str(env_root))
    assert run_task.resolve_session_root(home) == env_root
    # 显式参数最高
    assert (
        run_task.resolve_session_root(home, session_root=tmp_path / "explicit")
        == tmp_path / "explicit"
    )


def test_build_env_injects_gov_dsh_vars(monkeypatch, tmp_path) -> None:
    home = tmp_path / "home"
    monkeypatch.setenv("GOV_DSH_SESSION_ROOT", str(tmp_path / "env-sessions"))
    env = run_task.build_env(dsh_home=home)

    assert env["DSH_HOME"] == str(home)
    assert env["GOV_DSH_HOME"] == str(home)
    assert env["GOV_DSH_REPO"] == str(run_task.ROOT)
    assert env["GOV_DSH_SESSION_ROOT"] == str(tmp_path / "env-sessions")
    assert env["GOV_DSH_PYTHON"]
    assert env["ELECTRON_RUN_AS_NODE"] == "1"

    # 显式 session_root 优先于 env（run() 用它保证“写”与“找”同源）
    explicit = run_task.build_env(
        dsh_home=home, session_root=tmp_path / "explicit-sessions"
    )
    assert explicit["GOV_DSH_SESSION_ROOT"] == str(tmp_path / "explicit-sessions")

    # 显式 repo / python 参数优先
    custom = run_task.build_env(
        dsh_home=home, repo=tmp_path / "repo", python=tmp_path / "py.exe"
    )
    assert custom["GOV_DSH_REPO"] == str(tmp_path / "repo")
    assert custom["GOV_DSH_PYTHON"] == str(tmp_path / "py.exe")

    # extra_env 最高优先级；None 表示删除
    overridden = run_task.build_env(
        dsh_home=home,
        extra_env={"GOV_DSH_SESSION_ROOT": "D:/override", "GOV_DSH_PYTHON": None},
    )
    assert overridden["GOV_DSH_SESSION_ROOT"] == "D:/override"
    assert "GOV_DSH_PYTHON" not in overridden


def test_run_task_passes_same_session_root_to_child(monkeypatch, tmp_path) -> None:
    """`run()` 必须把**定位用的同一个绝对 session root** 注入子进程 env。"""
    captured: dict[str, str] = {}

    def fake_execute(command, *, cwd, env, prompt_bytes, timeout_s):
        captured.update(env)
        stdout = json.dumps({"type": "session", "sessionId": "session-path-0001"})
        return stdout.encode("utf-8") + b"\n", b"", 0, False, "", 0.01

    monkeypatch.setattr(run_task, "_execute", fake_execute)
    monkeypatch.setenv("GOV_DSH_SESSION_ROOT", str(tmp_path / "sessions-root"))

    result = run_task.run(
        "路径口径", run_dir=tmp_path / "run", task_id="root-match", dsh_home=tmp_path / "home"
    )

    root = Path(captured["GOV_DSH_SESSION_ROOT"])
    assert root.is_absolute()
    assert root == tmp_path / "sessions-root"
    assert result["meta"]["session_root"] == str(root)
    assert Path(captured["DSH_HOME"]) == tmp_path / "home"
    assert captured["GOV_DSH_HOME"] == str(tmp_path / "home")
    assert captured["GOV_DSH_REPO"] == str(run_task.ROOT)


def test_run_task_extra_env_session_root_is_used_for_locating(monkeypatch, tmp_path) -> None:
    """`extra_env` 里的 `GOV_DSH_SESSION_ROOT` 也要参与定位（写/找不能分叉）。"""
    captured: dict[str, str] = {}

    def fake_execute(command, *, cwd, env, prompt_bytes, timeout_s):
        captured.update(env)
        return b'{"type":"session","sessionId":"session-extra-1"}\n', b"", 0, False, "", 0.01

    monkeypatch.setattr(run_task, "_execute", fake_execute)
    monkeypatch.delenv("GOV_DSH_SESSION_ROOT", raising=False)
    extra = tmp_path / "extra-sessions"
    result = run_task.run(
        "extra env",
        run_dir=tmp_path / "run",
        task_id="extra-env",
        dsh_home=tmp_path / "home",
        extra_env={"GOV_DSH_SESSION_ROOT": str(extra)},
    )
    assert result["meta"]["session_root"] == str(extra)
    assert captured["GOV_DSH_SESSION_ROOT"] == str(extra)


# ---------------------------------------------------------------------------
# 4. setup_home：临时 home 可生成、可检查
# ---------------------------------------------------------------------------
def test_setup_home_generates_portable_home(tmp_path, capsys) -> None:
    home = tmp_path / "dsh-home"
    result = setup_home.setup(home)
    assert result["ok"] is True
    assert result["template_sha256"] == result["home_patch_sha256"]

    profile = home / "profiles" / "biz"
    patch = profile / "cordis.patch.yml"
    assert patch.read_bytes() == TEMPLATE.read_bytes()
    assert (profile / "cordis.yml").is_file()
    assert (profile / "package.json").is_file()
    assert (profile / "node_modules" / "@gov" / "pre-execute" / "package.json").is_file()
    assert (home / "sessions").is_dir()

    # 幂等 + --check 通过（按模板字节比较）
    assert all(
        action.startswith("unchanged") for action in setup_home.setup(home)["actions"]
    )
    assert setup_home.setup(home, check=True)["ok"] is True
    assert setup_home.main(["--home", str(home), "--check"]) == 0

    # --json 仍可用，且暴露模板/副本 sha256
    capsys.readouterr()  # 丢掉上一条命令的普通输出，只解析本次 JSON
    assert setup_home.main(["--home", str(home), "--check", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["check"] is True and payload["ok"] is True
    assert payload["template_sha256"] == payload["home_patch_sha256"]

    # 漂移必须被 --check 抓到（exit 1），不静默通过
    patch.write_text(patch.read_text(encoding="utf-8") + "\n# drift\n", encoding="utf-8")
    assert setup_home.main(["--home", str(home), "--check"]) == 1


def test_setup_home_default_follows_gov_dsh_home(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("GOV_DSH_HOME", raising=False)
    assert setup_home.default_home() == setup_home.DEFAULT_HOME
    monkeypatch.setenv("GOV_DSH_HOME", str(tmp_path / "env-home"))
    assert setup_home.default_home() == tmp_path / "env-home"


def test_current_repo_home_has_no_drift() -> None:
    """当前仓库 `dsh/dsh-home` 必须与模板同步（不同步就提示先跑 setup_home）。"""
    result = setup_home.setup(setup_home.DEFAULT_HOME, check=True)
    assert result["ok"] is True, (
        "dsh/dsh-home 与模板漂移，先运行 `python dsh/setup_home.py`：" + str(result["actions"])
    )
