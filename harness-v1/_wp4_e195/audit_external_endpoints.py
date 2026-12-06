#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WP4 外部依赖审计器（可复跑）。

用法：
    python audit_external_endpoints.py --tree harness-v1/deploy/bundle/tree/harness-v1
    python audit_external_endpoints.py --tree /root/gov/app

判定口径：
  * 只扫"运行时会加载"的目录（RUNTIME_DIRS）；tests/**、doc/**、*.md 单独归类，不算运行时。
  * 端点 = 代码/配置里出现的 http(s) URL 主机名。
  * 回环（127.0.0.0/8、localhost、::1、0.0.0.0）与 XML/Schema 命名空间不算外部端点。
  * 退出码：0 = 运行时外部端点 0 个；1 = 有外部端点（会逐条打印）。
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sys
from pathlib import Path

RUNTIME_DIRS = ["src", "api", "context", "obs", "training", "policy",
                "authz", "sandbox", "supply", "scripts", "plugins", "deploy"]
CODE_EXT = {".py", ".js", ".mjs", ".cjs", ".ts", ".yaml", ".yml", ".json", ".toml", ".sh"}
DOC_EXT = {".md", ".txt", ".rst"}

URL_RE = re.compile(r"https?://([A-Za-z0-9._\-]+)(:\d+)?", re.I)

# 允许的"非端点"主机：命名空间/占位符/文档示例
IGNORE_HOSTS = {
    "schemas.microsoft.com", "www.w3.org", "json-schema.org", "example.com",
    "example.org", "invalid", "testserver", "business.api.local", "lab.local",
    "evil.example", "user", "host", "url", "x",
}

KEY_PATTERNS = {
    "DEEPSEEK_API_KEY": re.compile(r"DEEPSEEK_API_KEY"),
    "OPENAI_API_KEY": re.compile(r"OPENAI_API_KEY"),
    "api.deepseek.com": re.compile(r"api\.deepseek\.com", re.I),
    "sk- literal": re.compile(r"['\"]sk-[A-Za-z0-9]{8,}['\"]"),
    "GOV_API_KEYS(入站鉴权)": re.compile(r"GOV_API_KEYS"),
}


def is_loopback(host: str) -> bool:
    if host.lower() in {"localhost", "localhost.localdomain"}:
        return True
    try:
        ip = ipaddress.ip_address(host)
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        return False


def iter_files(root: Path, exts: set[str]):
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in exts:
            continue
        if "__pycache__" in p.parts or "node_modules" in p.parts:
            continue
        if {"test", "tests", "testing"} & {x.lower() for x in p.parts}:
            continue
        if any(k in p.name for k in (".test.", "_test.", "test_")):
            continue
        yield p


def scan(root: Path) -> dict:
    runtime_hits: list[dict] = []
    doc_hits: list[dict] = []
    key_hits: list[dict] = []
    scanned = 0
    for p in iter_files(root, CODE_EXT | DOC_EXT):
        scanned += 1
        rel = p.relative_to(root).as_posix()
        is_doc = p.suffix.lower() in DOC_EXT
        in_runtime = rel.split("/")[0] in RUNTIME_DIRS and "/tests/" not in f"/{rel}" \
            and not rel.startswith("deploy/bundle/")
        try:
            text = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in URL_RE.finditer(text):
            host = m.group(1).lower()
            if is_loopback(host) or host in IGNORE_HOSTS:
                continue
            line = text.count("\n", 0, m.start()) + 1
            hit = {"file": rel, "line": line, "url": m.group(0), "host": host}
            (doc_hits if is_doc else runtime_hits).append(hit)
        for name, rx in KEY_PATTERNS.items():
            for m in rx.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                key_hits.append({"file": rel, "line": line, "pattern": name,
                                 "runtime": in_runtime})
    return {"root": str(root), "files_scanned": scanned,
            "runtime_external_endpoints": runtime_hits,
            "doc_only_mentions": doc_hits,
            "key_pattern_hits": key_hits,
            "runtime_external_count": len(runtime_hits)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree", required=True)
    ap.add_argument("--json", default="")
    args = ap.parse_args(argv)
    rep = scan(Path(args.tree).resolve())
    if args.json:
        Path(args.json).write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[audit] tree={rep['root']}  files={rep['files_scanned']}")
    print(f"[audit] 运行时外部端点 = {rep['runtime_external_count']}")
    for h in rep["runtime_external_endpoints"]:
        print(f"  !! {h['file']}:{h['line']}  {h['url']}")
    print(f"[audit] 文档/说明里的 URL（不算端点） = {len(rep['doc_only_mentions'])}")
    for h in rep["doc_only_mentions"][:5]:
        print(f"  .. {h['file']}:{h['line']}  {h['url']}")
    print(f"[audit] key 相关命中 = {len(rep['key_pattern_hits'])}")
    for h in rep["key_pattern_hits"][:10]:
        print(f"  key {h['pattern']:24s} {h['file']}:{h['line']} runtime={h['runtime']}")
    return 0 if rep["runtime_external_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
