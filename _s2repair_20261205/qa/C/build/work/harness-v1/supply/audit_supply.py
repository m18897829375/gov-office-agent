#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""工具供应链准入检查（MCP allowlist + 脚本哈希 + 工具描述哈希 + 未授权 server）。

设计原则
--------
1. **allowlist 是唯一授权来源**：profile 里出现了 allowlist 之外的 MCP server 就是违规；
2. **文件哈希**：server 脚本内容一旦变化必须重新审批（防"同名脚本换实现"）；
3. **工具描述哈希**：同名工具的 description 被改写（"工具投毒"）必须重新审批；
4. **fail-closed**：allowlist/profile 读不了或格式非法 → exit 2，不当作"通过"；
5. **`--update-hashes` 只打印建议值**，绝不自动改写 allowlist —— 自动改写会把漂移洗成合规。

退出码：0 全部合规｜1 有违规｜2 输入非法（fail-closed）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

HERE = Path(__file__).resolve().parent
DEFAULT_ALLOWLIST = HERE / "allowlist.yaml"
MCP_CLIENT_PLUGIN = "@deepseek-ai/dsh-mcp-client"

EXIT_OK = 0
EXIT_VIOLATION = 1
EXIT_INPUT_ERROR = 2


class SupplyInputError(RuntimeError):
    """输入文件不可读 / 非法（fail-closed，exit 2）。"""


@dataclass
class Report:
    profile: str
    allowlist: str
    violations: list[dict] = field(default_factory=list)
    checked: dict = field(default_factory=dict)
    suggested: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.violations

    def add(self, code: str, server: str, detail: str, **extra: Any) -> None:
        item = {"code": code, "server": server, "detail": detail}
        item.update(extra)
        self.violations.append(item)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "profile": self.profile,
            "allowlist": self.allowlist,
            "checked": self.checked,
            "violations": self.violations,
            "suggested_hashes": self.suggested,
        }


# ---------------------------------------------------------------- YAML


class _TolerantLoader(yaml.SafeLoader):
    """DSH profile 里有 `!!js process.env.X ?? '...'`，SafeLoader 会直接抛错。

    供应链检查不执行 JS：未知标签一律解析为 None，只关心结构。
    """


def _ignore_tag(loader: yaml.Loader, tag_suffix: str, node: yaml.Node) -> None:
    return None


_TolerantLoader.add_multi_constructor("!", _ignore_tag)
_TolerantLoader.add_multi_constructor("tag:yaml.org,2002:js", _ignore_tag)


def load_yaml(path: Path) -> Any:
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise SupplyInputError(f"cannot read {path}: {exc}") from exc
    try:
        return yaml.load(raw, Loader=_TolerantLoader)  # noqa: S506 - 受控输入
    except yaml.YAMLError as exc:
        raise SupplyInputError(f"invalid YAML in {path}: {exc}") from exc


# ---------------------------------------------------------------- allowlist


def load_allowlist(path: Path) -> list[dict]:
    doc = load_yaml(path)
    if not isinstance(doc, dict) or "servers" not in doc:
        raise SupplyInputError(f"{path}: allowlist must be a mapping with a 'servers' list")
    servers = doc.get("servers")
    if not isinstance(servers, list):
        raise SupplyInputError(f"{path}: 'servers' must be a list")
    out = []
    for i, entry in enumerate(servers):
        if not isinstance(entry, dict):
            raise SupplyInputError(f"{path}: servers[{i}] must be a mapping")
        name = entry.get("name")
        if not isinstance(name, str) or not name:
            raise SupplyInputError(f"{path}: servers[{i}].name missing")
        if not isinstance(entry.get("tools", []), list):
            raise SupplyInputError(f"{path}: servers[{i}].tools must be a list")
        network = str(entry.get("network", "none"))
        if network not in ("none", "allowlist"):
            raise SupplyInputError(
                f"{path}: servers[{i}].network must be 'none' or 'allowlist', got {network!r}"
            )
        out.append(entry)
    return out


# ---------------------------------------------------------------- profile


def _walk(node: Any) -> Iterable[dict]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def iter_mcp_rows(profile_doc: Any) -> list[dict]:
    """找出 profile 里所有 `dsh-mcp-client` 行（允许出现在 insert: 里）。"""
    rows = []
    seen: set[int] = set()
    for node in _walk(profile_doc):
        if node.get("name") != MCP_CLIENT_PLUGIN:
            continue
        if id(node) in seen:
            continue
        seen.add(id(node))
        cfg = node.get("config") or {}
        if not isinstance(cfg, dict):
            cfg = {}
        argv = cfg.get("args") or []
        if not isinstance(argv, list):
            argv = [argv]
        rows.append(
            {
                "row_id": node.get("id", ""),
                "server": cfg.get("serverName") or "",
                "transport": cfg.get("transport") or "",
                "command": cfg.get("command") or "",
                "args": [str(a) for a in argv],
                "cwd": cfg.get("cwd") or "",
            }
        )
    return rows


# ---------------------------------------------------------------- checks


def _sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _resolve(path_str: str, base: Path) -> Path:
    p = Path(path_str)
    if p.is_absolute():
        return p
    return (base / p).resolve()


def _norm(value: str) -> str:
    """路径比较归一化：统一分隔符；Windows 盘符路径不区分大小写。"""
    s = str(value).strip().replace("\\", "/")
    if re.match(r"^[a-zA-Z]:/", s):
        return s.lower()
    return s


def audit(
    profile_path: Path | str,
    allowlist_path: Path | str = DEFAULT_ALLOWLIST,
    tools_snapshot_path: Path | str | None = None,
) -> Report:
    profile_path = Path(profile_path)
    allowlist_path = Path(allowlist_path)
    rep = Report(profile=str(profile_path), allowlist=str(allowlist_path))

    servers = load_allowlist(allowlist_path)
    if not servers:
        rep.add("ALLOWLIST_EMPTY", "*", "allowlist has no servers; everything is unauthorized")

    profile_doc = load_yaml(profile_path)
    rows = iter_mcp_rows(profile_doc)
    by_name = {s["name"]: s for s in servers}
    base = allowlist_path.parent

    declared = set()
    rows_by_server: dict[str, dict] = {}
    for row in rows:
        name = row["server"]
        if not name:
            rep.add(
                "SERVER_NAME_MISSING",
                row.get("row_id") or "*",
                "mcp-client row has no config.serverName",
            )
            continue
        declared.add(name)
        rows_by_server.setdefault(name, row)
        if name not in by_name:
            rep.add(
                "UNAUTHORIZED_SERVER",
                name,
                f"profile mounts MCP server {name!r} ({row['row_id']}) but allowlist has no entry",
                command=row["command"],
                args=row["args"],
            )

    snapshot: dict | None = None
    if tools_snapshot_path is not None:
        snap_path = Path(tools_snapshot_path)
        snap_doc = load_yaml(snap_path)
        if not isinstance(snap_doc, dict):
            raise SupplyInputError(f"{snap_path}: tools snapshot must be a mapping")
        snapshot = {k: v for k, v in snap_doc.items() if not str(k).startswith("_")}

    checked_servers = 0
    checked_tools = 0
    for entry in servers:
        name = entry["name"]
        checked_servers += 1
        file_field = entry.get("server_file")
        expected = entry.get("server_file_sha256")
        if not file_field or not expected:
            rep.add(
                "ALLOWLIST_ENTRY_INCOMPLETE",
                name,
                "entry needs server_file and server_file_sha256",
            )
        else:
            target = _resolve(str(file_field), base)
            if not target.exists():
                rep.add("SCRIPT_MISSING", name, f"server file not found: {target}")
            else:
                actual = _sha256_file(target)
                if actual != expected:
                    rep.add(
                        "SCRIPT_HASH_DRIFT",
                        name,
                        f"{target.name} changed: expected {expected[:23]}… actual {actual[:23]}…",
                        path=str(target),
                        expected=expected,
                        actual=actual,
                    )
                    rep.suggested.append({"server": name, "server_file_sha256": actual})

        tools = entry.get("tools") or []
        # 关键：只比 serverName 不够 —— 同名 server 可以被指到另一个可执行/脚本。
        # 因此 profile 里实际声明的 command/args 必须与 allowlist 一致。
        row = rows_by_server.get(name)
        if row is not None:
            declared_command = str(entry.get("command") or "")
            if declared_command and row["command"] and _norm(declared_command) != _norm(row["command"]):
                rep.add(
                    "SERVER_COMMAND_DRIFT",
                    name,
                    f"profile command {row['command']!r} != allowlist {declared_command!r}",
                    expected=declared_command,
                    actual=row["command"],
                )
            declared_args = [str(a) for a in (entry.get("args") or [])]
            if declared_args:
                actual_args = row["args"]
                if [_norm(a) for a in declared_args] != [_norm(a) for a in actual_args]:
                    rep.add(
                        "SERVER_ARGS_DRIFT",
                        name,
                        f"profile args {actual_args} != allowlist {declared_args}",
                        expected=declared_args,
                        actual=actual_args,
                    )
        if snapshot is not None and name in snapshot:
            current = {t["name"]: t for t in snapshot[name] if isinstance(t, dict)}
            for spec in tools:
                if not isinstance(spec, dict) or not spec.get("name"):
                    raise SupplyInputError(f"allowlist entry {name!r} has a tool without name")
                tool_name = spec["name"]
                checked_tools += 1
                if tool_name not in current:
                    rep.add(
                        "TOOL_MISSING",
                        name,
                        f"allowlisted tool {tool_name!r} is gone from the server",
                        tool=tool_name,
                    )
                    continue
                desc = current[tool_name].get("description", "")
                actual = _sha256_text(desc)
                expected = spec.get("description_sha256")
                if expected and actual != expected:
                    rep.add(
                        "TOOL_DESC_DRIFT",
                        name,
                        f"tool {tool_name!r} description changed",
                        tool=tool_name,
                        expected=expected,
                        actual=actual,
                    )
                    rep.suggested.append(
                        {"server": name, "tool": tool_name, "description_sha256": actual}
                    )
            allowlisted_tools = {s.get("name") for s in tools if isinstance(s, dict)}
            for tool_name in current:
                if tool_name not in allowlisted_tools:
                    rep.add(
                        "TOOL_UNAUTHORIZED",
                        name,
                        f"server exposes tool {tool_name!r} not present in allowlist",
                        tool=tool_name,
                    )
        elif snapshot is not None and name not in snapshot:
            rep.add(
                "SNAPSHOT_SERVER_MISSING",
                name,
                "tools snapshot has no entry for this allowlisted server",
            )

    for name in by_name:
        if name not in declared:
            # allowlist 里有、profile 里没挂：提示但不是违规（allowlist 可包含备用 server）
            rep.checked.setdefault("allowlisted_not_mounted", []).append(name)

    rep.checked.update(
        {
            "mcp_rows": len(rows),
            "allowlist_servers": len(servers),
            "servers_checked": checked_servers,
            "tools_checked": checked_tools,
            "tools_snapshot": str(tools_snapshot_path) if tools_snapshot_path else None,
        }
    )
    return rep


# ---------------------------------------------------------------- CLI


def _print_human(rep: Report) -> None:
    status = "PASS" if rep.ok else "FAIL"
    print(f"[supply] {status}  profile={rep.profile}")
    print(f"[supply] allowlist={rep.allowlist}")
    print(f"[supply] checked: {json.dumps(rep.checked, ensure_ascii=False)}")
    if rep.ok:
        return
    print(f"[supply] {len(rep.violations)} violation(s):")
    for v in rep.violations:
        print(f"  - {v['code']} [{v['server']}] {v['detail']}")


def _print_suggestions(rep: Report) -> None:
    if not rep.suggested:
        print("[supply] no drift; nothing to suggest")
        return
    print("# ---- suggested hashes (NOT applied) ----")
    by_server: dict[str, list[dict]] = {}
    for item in rep.suggested:
        by_server.setdefault(item["server"], []).append(item)
    for server, items in by_server.items():
        for item in items:
            if "server_file_sha256" in item:
                print(f"# server {server}: server_file_sha256: {item['server_file_sha256']}")
            if "tool" in item:
                print(
                    f"# server {server} tool {item['tool']}: "
                    f"description_sha256: {item['description_sha256']}"
                )
    print("# ---- review the change, then edit supply/allowlist.yaml by hand ----")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="MCP 工具供应链准入检查")
    sub = ap.add_subparsers(dest="cmd", required=True)

    scan = sub.add_parser("scan", help="检查 profile 与 allowlist")
    scan.add_argument("--profile", required=True)
    scan.add_argument("--allowlist", default=str(DEFAULT_ALLOWLIST))
    scan.add_argument("--tools-snapshot", default="")
    scan.add_argument("--report", default="", help="写 report.json 的路径")
    scan.add_argument("--update-hashes", action="store_true", help="打印建议哈希（不写文件）")
    scan.add_argument("--json", action="store_true", help="stdout 输出 JSON")

    args = ap.parse_args(argv)
    if args.cmd != "scan":
        ap.error("unknown command")

    try:
        rep = audit(
            Path(args.profile),
            Path(args.allowlist),
            Path(args.tools_snapshot) if args.tools_snapshot else None,
        )
    except SupplyInputError as exc:
        print(f"[supply] INPUT-ERROR (fail-closed): {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    if args.report:
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(
            json.dumps(rep.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(f"[supply] report: {out}")

    if args.json:
        print(json.dumps(rep.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_human(rep)

    if args.update_hashes:
        _print_suggestions(rep)

    return EXIT_OK if rep.ok else EXIT_VIOLATION


if __name__ == "__main__":
    raise SystemExit(main())
