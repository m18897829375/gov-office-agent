"""D3：幂等部署 DSH 隔离 home（`dsh/dsh-home`）与 DSH 侧策略。

做四件事（都可重复执行，结果一致）：

1. `profiles/biz/{cordis.yml,package.json}`：缺则写、内容有漂移则覆盖（固定内容）；
2. `profiles/biz/cordis.patch.yml`：从 `dsh/profile/cordis.patch.yml` **逐字节**同步
   （模板是单一来源；home 里那份才是运行期生效的）；
3. `profiles/biz/node_modules/@gov/{pre-execute,approval,shared}`：从 `plugins/gov-*`
   **复制**（不建符号链接、不手工改；按内容摘要判断是否需要重拷）；
4. `dsh/policy.dsh.rules.json`：从仓库 `policy/policy.rules.json` 派生 DSH 侧策略。

为什么需要第 4 步
------------------
DSH 把 MCP 工具暴露成 `mcp__<serverName>__<toolName>`（实测：`mcp__deterministic-lab__start_batch`），
而仓库策略的规则写的是协议名 `biz.draft.write`。名字不同 → L1 只会命中默认 deny，
把 6 个业务工具全部拒掉。派生策略只做**前缀映射**：把 `biz.*` 的 tools 元数据与规则
克隆成 `mcp__business__biz_*`，其余（deny-secret 首规则、egress、defaults）逐字段沿用，
并按 `gov_harness.models.content_digest` 的同一口径重算 fingerprint。

用法：
    python dsh/setup_home.py                     # 部署（默认 dsh/dsh-home）
    python dsh/setup_home.py --home D:/gov/home  # 部署到指定 home（离线包换机）
    python dsh/setup_home.py --check             # 只检查，有漂移 exit 1

可移植（WP13-B1）
-----------------
模板 `dsh/profile/cordis.patch.yml` 里**没有宿主机绝对路径**：运行期路径全部由
`!!js process.env.GOV_DSH_*` 求值（启动器 `dsh/run_task.py` 注入）。因此本脚本对任何
`--home` 都是**逐字节复制模板**，不做渲染；`--check` 也就按模板字节比较——复制机制与
渲染机制不会各说各话。默认 home 可用 `GOV_DSH_HOME` 覆盖，`--home` 优先级最高。
"""

from __future__ import annotations

import argparse
import copy
import filecmp
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT / "src", ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

#: 仓库相对默认 home（**不含宿主机用户名**）；`GOV_DSH_HOME` / `--home` 可覆盖。
DEFAULT_HOME = ROOT / "dsh" / "dsh-home"


def default_home() -> Path:
    """默认安装目标：`$GOV_DSH_HOME` → 仓库相对 `dsh/dsh-home`。"""
    raw = str(os.environ.get("GOV_DSH_HOME") or "").strip()
    return Path(raw) if raw else DEFAULT_HOME


PROFILE_NAME = "biz"
TEMPLATE_PATCH = ROOT / "dsh" / "profile" / "cordis.patch.yml"
REPO_POLICY = ROOT / "policy" / "policy.rules.json"
DERIVED_POLICY = ROOT / "dsh" / "policy.dsh.rules.json"
PLUGINS = (
    ("gov-pre-execute", "pre-execute"),
    ("gov-approval", "approval"),
    ("gov-shared", "shared"),
)
MCP_PREFIX = "mcp__business__"
#: 业务 MCP 面的 6 个工具：协议名 ↔ DSH 暴露名（点 → 下划线）
PROTOCOL_TOOLS: tuple[str, ...] = (
    "biz.read_context",
    "biz.draft.validate",
    "biz.task.status",
    "biz.draft.write",
    "biz.draft.submit",
    "biz.revision.revise",
)

CORDIS_YML = """# dsh profile root — an empty entry list. The tree is composed as patches:
# each bundle in package.json's dsh.profile.bundles, then cordis.patch.yml, then any
# --patch overlays. Edit cordis.patch.yml, not this file.
[]
"""

PACKAGE_JSON = """{
  "name": "dsh-profile-biz",
  "private": true,
  "dependencies": {},
  "dsh": {
    "profile": {
      "bundles": [
        "@deepseek-ai/dsh-base",
        "@deepseek-ai/dsh-headless"
      ]
    }
  }
}
"""


# ---------------------------------------------------------------------------
# 内容摘要 / 目录比较
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_manifest(root: Path) -> dict[str, str]:
    """`相对路径 -> sha256`；目录不存在 → `{}`。"""
    if not root.is_dir():
        return {}
    manifest: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            manifest[path.relative_to(root).as_posix()] = sha256_file(path)
    return manifest


def mcp_name(protocol_tool: str) -> str:
    """`biz.draft.write` → `mcp__business__biz_draft_write`（DSH 的 MCP 暴露名）。"""
    return MCP_PREFIX + protocol_tool.replace(".", "_")


# ---------------------------------------------------------------------------
# 策略派生
# ---------------------------------------------------------------------------
def derive_policy(source: dict[str, Any]) -> dict[str, Any]:
    """在仓库策略上**只加前缀映射**，返回新的策略文档（含重算的 fingerprint）。"""
    from gov_harness.models import content_digest

    derived = copy.deepcopy(source)
    tools = dict(derived.get("tools") or {})
    for name in PROTOCOL_TOOLS:
        if name in tools:
            tools[mcp_name(name)] = copy.deepcopy(tools[name])
    derived["tools"] = tools

    rules: list[dict[str, Any]] = []
    for rule in derived.get("rules") or []:
        rules.append(rule)
        tool = str(rule.get("tool") or "")
        if tool in PROTOCOL_TOOLS:
            clone = copy.deepcopy(rule)
            clone["tool"] = mcp_name(tool)
            clone["name"] = f"{rule.get('name') or 'rule'}-mcp"
            rules.append(clone)
    derived["rules"] = rules

    derived["name"] = f"{source.get('name') or 'policy'}+dsh-mcp-prefix"
    derived["derived_from"] = {
        "policy": "policy/policy.rules.json",
        "policy_fingerprint": source.get("policy_fingerprint"),
        "mcp_prefix": MCP_PREFIX,
        "tools": [mcp_name(name) for name in PROTOCOL_TOOLS],
    }
    document = {k: v for k, v in derived.items() if k != "policy_fingerprint"}
    derived["policy_fingerprint"] = content_digest(
        {"version": "dsh-mcp-prefix-v1", "name": derived["name"], "document": document}
    )
    return derived


def derived_policy_text(source: dict[str, Any]) -> str:
    return (
        json.dumps(derive_policy(source), ensure_ascii=False, indent=2, sort_keys=True)
        + "\n"
    )


# ---------------------------------------------------------------------------
# 部署动作
# ---------------------------------------------------------------------------
def _write_if_changed(path: Path, text: str, *, check: bool, actions: list[str]) -> None:
    target = path
    current = target.read_text(encoding="utf-8") if target.is_file() else None
    if current == text:
        actions.append(f"unchanged {target}")
        return
    actions.append(f"{'drift' if check else 'written'} {target}")
    if not check:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def _sync_file(source: Path, target: Path, *, check: bool, actions: list[str]) -> None:
    if not source.is_file():
        raise FileNotFoundError(f"template not found: {source}")
    if target.is_file() and filecmp.cmp(source, target, shallow=False):
        actions.append(f"unchanged {target}")
        return
    actions.append(f"{'drift' if check else 'copied'} {target}")
    if not check:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)


def _copy_plugin(
    source: Path, target: Path, *, check: bool, actions: list[str]
) -> None:
    if not source.is_dir():
        raise FileNotFoundError(f"plugin source not found: {source}")
    if tree_manifest(source) == tree_manifest(target):
        actions.append(f"unchanged {target}")
        return
    actions.append(f"{'drift' if check else 'copied'} {target}")
    if check:
        return
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target)


def setup(
    home: str | Path | None = None,
    *,
    check: bool = False,
) -> dict[str, Any]:
    """部署（或检查）隔离 home；返回 `{"home":…, "actions":[…], "ok":bool, "check":bool}`。

    `home` 缺省时用 `default_home()`（`$GOV_DSH_HOME` → 仓库相对 `dsh/dsh-home`）。
    `cordis.patch.yml` 对任何目标 home 都是**逐字节复制模板**（模板不含宿主机绝对
    路径，运行期路径由 `GOV_DSH_*` 求值），所以 `--check` 的判据与部署动作完全同源。
    """
    target_home = Path(home or default_home())
    profile = target_home / "profiles" / PROFILE_NAME
    actions: list[str] = []

    _write_if_changed(
        profile / "cordis.yml", CORDIS_YML, check=check, actions=actions
    )
    _write_if_changed(
        profile / "package.json", PACKAGE_JSON, check=check, actions=actions
    )
    _sync_file(
        TEMPLATE_PATCH, profile / "cordis.patch.yml", check=check, actions=actions
    )

    for package, short in PLUGINS:
        _copy_plugin(
            ROOT / "plugins" / package,
            profile / "node_modules" / "@gov" / short,
            check=check,
            actions=actions,
        )

    if not REPO_POLICY.is_file():
        raise FileNotFoundError(f"repo policy not found: {REPO_POLICY}")
    source_policy = json.loads(REPO_POLICY.read_text(encoding="utf-8"))
    _write_if_changed(
        DERIVED_POLICY,
        derived_policy_text(source_policy),
        check=check,
        actions=actions,
    )

    sessions = target_home / "sessions"
    if sessions.is_dir():
        actions.append(f"unchanged {sessions}")
    else:
        actions.append(f"{'drift' if check else 'created'} {sessions}")
        if not check:
            sessions.mkdir(parents=True, exist_ok=True)

    drift = any(action.startswith(("drift", "copied", "written", "created")) for action in actions)
    home_patch = profile / "cordis.patch.yml"
    return {
        "home": str(target_home),
        "profile": str(profile),
        "policy": str(DERIVED_POLICY),
        # 模板与 home 副本的 sha256：`--json` 下可直接证明「逐字节同步」。
        "template_sha256": sha256_file(TEMPLATE_PATCH),
        "home_patch_sha256": (
            sha256_file(home_patch) if home_patch.is_file() else None
        ),
        "actions": actions,
        "check": bool(check),
        "ok": not (check and drift),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="D3 DSH 隔离 home 部署（幂等）")
    parser.add_argument(
        "--home",
        default=None,
        help=(
            "安装目标（默认：$GOV_DSH_HOME，否则仓库相对 dsh/dsh-home）；"
            "离线包换机时指向新目录"
        ),
    )
    parser.add_argument("--check", action="store_true", help="只检查漂移，不写文件")
    parser.add_argument("--json", action="store_true", help="输出 JSON 摘要")
    args = parser.parse_args(argv)

    result = setup(args.home, check=args.check)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        for action in result["actions"]:
            print(f"[dsh-home] {action}")
        print(f"[dsh-home] home={result['home']} check={result['check']} ok={result['ok']}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = [
    "CORDIS_YML",
    "DEFAULT_HOME",
    "DERIVED_POLICY",
    "MCP_PREFIX",
    "PACKAGE_JSON",
    "PLUGINS",
    "PROFILE_NAME",
    "PROTOCOL_TOOLS",
    "REPO_POLICY",
    "TEMPLATE_PATCH",
    "default_home",
    "derive_policy",
    "derived_policy_text",
    "main",
    "mcp_name",
    "setup",
    "sha256_file",
    "tree_manifest",
]
