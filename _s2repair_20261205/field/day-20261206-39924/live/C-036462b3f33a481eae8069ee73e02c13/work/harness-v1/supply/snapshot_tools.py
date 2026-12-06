#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 MCP server 源码**静态**提取工具清单快照（不用启动服务、不联网）。

为什么要它
----------
供应链检查需要"当前工具描述"的权威副本，用来和 allowlist 里的
`description_sha256` 比对（防"工具投毒"：同一个工具名、描述被悄悄改写成指令）。
启动 server 再调 `list_tools` 需要 mcp 运行时且会执行模块副作用（读语料、写日志），
不适合作为准入检查的前置步骤；本项目 server 的工具都是
`@mcp.tool(description=...)` 装饰的顶层函数，静态解析足够。

解析规则（与 `deterministic_lab_server.py` 的实际写法对应）
-----------------------------------------------------------
1. `TOOL_DESC[...]` 引用 → 解析 `TOOL_DESC_NEW` 字典（**忽略运行时 C2/env 开关**；
   生产应 pin `LAB_TOOL_DESC`，否则描述模式变化本身就会被判成漂移 —— 这是有意的）。
2. `description="字面量"` → 直接取。
3. `description=("a" "b")` 多行相邻字符串 → 按顺序拼接（Python 隐式连接语义）。
4. `@mcp.tool()` 无 description → 空字符串。
5. 缩进 > 0 的装饰器（如 `if LAB_COMPOSITE==1` 内）标 `conditional: true`，
   漂移检查只强制 `conditional: false` 的工具。

快照格式（`--tools-snapshot` 的输入）::

    {"_meta": {...}, "deterministic-lab": [{"name":..., "description":..., "conditional":...}]}

`_meta` 以下划线开头，检查器会忽略。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

DEFAULT_SERVER_NAME = "deterministic-lab"


def _sha256_text(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _extract_dict_block(lines: list[str], start_pat: str) -> dict[str, str]:
    """解析形如 `NAME = { "k": "v", ... }` 的顶层字典（只支持字符串值）。"""
    idx = None
    for i, line in enumerate(lines):
        if re.match(start_pat, line):
            idx = i
            break
    if idx is None:
        return {}
    out: dict[str, str] = {}
    depth = 0
    for line in lines[idx:]:
        stripped = line.strip()
        if "=" in line and depth == 0:
            depth += line.count("{") - line.count("}")
            continue
        depth += line.count("{") - line.count("}")
        m = re.match(r'\s*"([^"]+)":\s*"((?:[^"\\]|\\.)*)",?\s*$', line)
        if m:
            out[m.group(1)] = _unescape(m.group(2))
        if depth <= 0:
            break
    return out


def _unescape(raw: str) -> str:
    try:
        return json.loads('"' + raw + '"')
    except json.JSONDecodeError:
        return raw


def _read_group(text: str, open_idx: int) -> tuple[str, int]:
    """从 `text[open_idx] == '('` 起截到配对的 `)`（字符串感知）。"""
    assert text[open_idx] == "("
    depth = 0
    in_str: str | None = None
    escaped = False
    for i in range(open_idx, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in "\"'":
            in_str = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return text[open_idx : i + 1], i
    raise ValueError("unbalanced parentheses in @mcp.tool(...)")


_STR_LIT = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _string_literals(expr: str) -> list[str]:
    return [_unescape(m.group(1)) for m in _STR_LIT.finditer(expr)]


def _resolve_description(decorator: str, tool_desc: dict[str, str]) -> str:
    m = re.search(r"description\s*=\s*", decorator)
    if not m:
        return ""
    rest = decorator[m.end() :].strip()
    if rest.startswith("("):
        group, _ = _read_group(rest, 0)
        return "".join(_string_literals(group))
    ref = re.match(r'TOOL_DESC\[\s*["\']([^"\']+)["\']\s*\]', rest)
    if ref:
        key = ref.group(1)
        if key not in tool_desc:
            raise KeyError(f"TOOL_DESC_NEW has no key {key!r}")
        return tool_desc[key]
    lits = _string_literals(rest)
    if lits:
        return lits[0]
    # 非字符串表达式（变量等）——显式失败，绝不猜
    raise ValueError(f"cannot statically resolve description: {rest[:60]!r}")


def extract_tools(source_path: str | Path) -> list[dict]:
    path = Path(source_path)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    tool_desc = _extract_dict_block(lines, r"^TOOL_DESC_NEW\s*=\s*\{")

    tools: list[dict] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        if "@mcp.tool" not in line:
            i += 1
            continue
        indent = len(line) - len(line.lstrip())
        # 拼接装饰器全文（可能跨多行）
        start = i
        chunk = "\n".join(lines[start : min(start + 40, n)])
        at = chunk.index("@mcp.tool")
        paren = chunk.index("(", at)
        decorator, _end = _read_group(chunk, paren)
        name = None
        for j in range(start + 1, min(start + 60, n)):
            m = re.match(r"^(\s*)def (\w+)\(", lines[j])
            if m:
                name = m.group(2)
                break
        if name is None:
            raise ValueError(f"@mcp.tool at line {start + 1} has no following def")
        tools.append(
            {
                "name": name,
                "description": _resolve_description(decorator, tool_desc),
                "conditional": indent > 0,
                "line": start + 1,
            }
        )
        i = start + 1
    return tools


def build_snapshot(
    server_name: str, source_path: str | Path, *, server_file_sha256: str | None = None
) -> dict:
    path = Path(source_path)
    tools = extract_tools(path)
    if server_file_sha256 is None:
        server_file_sha256 = "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    return {
        "_meta": {
            "mode": "source-static",
            "server": server_name,
            "source": str(path),
            "server_file_sha256": server_file_sha256,
            "tool_count": len(tools),
            "conditional_tool_count": sum(1 for t in tools if t["conditional"]),
            "note": "解析 @mcp.tool(description=...)；TOOL_DESC[...] 取 TOOL_DESC_NEW；"
                    "运行时 LAB_TOOL_DESC/C2 改描述将被判为漂移（有意）。",
        },
        server_name: [
            {
                "name": t["name"],
                "description": t["description"],
                "conditional": t["conditional"],
                "description_sha256": _sha256_text(t["description"]),
            }
            for t in tools
        ],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="从 MCP server 源码静态生成工具清单快照")
    ap.add_argument("--server", default=DEFAULT_SERVER_NAME)
    ap.add_argument("--source", required=True, help="server 的 .py 路径")
    ap.add_argument("--out", default="", help="输出 JSON 路径；缺省写 stdout")
    args = ap.parse_args(argv)

    snap = build_snapshot(args.server, args.source)
    payload = json.dumps(snap, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        Path(args.out).write_text(payload, encoding="utf-8", newline="\n")
        print(f"[snapshot] {args.out} tools={snap['_meta']['tool_count']} "
              f"conditional={snap['_meta']['conditional_tool_count']}")
    else:
        sys.stdout.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
