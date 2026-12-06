#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Multi-Agent 放开门禁检查（T-23 / doc/design/d-gating.md）。

判定逻辑（fail-closed）：

1. 解析 DSH profile（cordis patch），识别多 Agent 行
   （`subagent*` / `agent-team*` / `workflow*` / `ptc-runtime*` / `tool-ralph*`）。
2. **全部显式关闭或缺失 → PASS**（`multi_agent.enabled=false`）。
3. 任一行被启用 → 必须提供 gating 配置，且四项门禁
   （finish 归编排层 / 策略统一 / 预算按 root / 审计可关联）全部满足：
   `satisfied: true` + 证据路径存在 + 可机械检查的 env 项成立。
4. 无论是否启用，都要检查 profile 里的 MCP server 是否都在 allowlist 内。

退出码：
  0 = 通过
  1 = 违规（report.violations 非空）
  2 = 输入/配置错误（fail-closed，绝不当成通过）

诚实边界：G1/G3/G4 是**行为类**门禁，本脚本只校验"声明 + 证据路径存在 + 可机械项"，
证据内容需安全评审人工复核。详见 d-gating.md §5。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

import yaml

HARNESS_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REPO_ROOT = HARNESS_ROOT.parent

EXIT_OK = 0
EXIT_VIOLATION = 1
EXIT_INPUT = 2

# 必须"显式关闭"的核心多 Agent 行（E61 之后物理关闭的那批）。
MULTI_AGENT_CORE: tuple[str, ...] = (
    "subagent",
    "tool-subagent",
    "tool-subagent-fork",
    "tool-subagent-control",
    "subagent-spawn-in-process",
    "subagent-fork-in-process",
    "agent-team",
    "tool-agent-team",
    "tool-workflow",
    "workflow-ptc",
    "ptc-runtime",
)

# 其他可能引入多 Agent 的行：出现且启用也算。
MULTI_AGENT_PREFIXES: tuple[str, ...] = (
    "subagent",
    "agent-team",
    "tool-agent-team",
    "workflow",
    "ptc-runtime",
    "tool-ralph",
)

MCP_PLUGIN_NAMES: frozenset[str] = frozenset({"@deepseek-ai/dsh-mcp-client"})

MANDATORY_AUDIT_FIELDS: tuple[str, ...] = ("parent_session_id", "root_task_id")

GATE_IDS: tuple[str, ...] = (
    "finish_orchestrator_only",
    "unified_policy",
    "root_scope_budget",
    "audit_correlation",
)


class _ProfileLoader(yaml.SafeLoader):
    """DSH profile 里会出现 `!!js <expr>` 这类自定义标量标签（launcher 求值），
    静态检查时按字符串读入即可；未知标签一律降级为标量/结构，不让解析失败。"""


def _construct_unknown(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return [loader.construct_object(item, deep=True) for item in node.value]
    if isinstance(node, yaml.MappingNode):
        return {loader.construct_object(k, deep=True): loader.construct_object(v, deep=True) for k, v in node.value}
    return None


_ProfileLoader.add_constructor("tag:yaml.org,2002:js", _construct_unknown)
_ProfileLoader.add_constructor("!js", _construct_unknown)
_ProfileLoader.add_multi_constructor("", lambda loader, suffix, node: _construct_unknown(loader, node))


class InputError(RuntimeError):
    """输入/配置错误 → exit 2（fail-closed）。"""


# ----------------------------------------------------------------------
# 基础读取
# ----------------------------------------------------------------------


def load_yaml(path: Path, *, what: str) -> Any:
    if not path.exists():
        raise InputError(f"{what} not found: {path}")
    try:
        with path.open("r", encoding="utf-8-sig") as fh:
            return yaml.load(fh, Loader=_ProfileLoader)
    except yaml.YAMLError as exc:  # 非法 YAML → fail-closed
        raise InputError(f"{what} is not valid YAML: {path}: {exc}") from exc


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()


def parse_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        raise InputError(f"env file not found: {path}")
    env: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            env[key] = value
    return env


def _norm_path(p: Any) -> str:
    return str(p).replace("\\", "/")


# ----------------------------------------------------------------------
# profile 解析
# ----------------------------------------------------------------------


def iter_rows(patch: Any) -> Iterator[dict[str, Any]]:
    if not isinstance(patch, list):
        raise InputError("profile must be a YAML list of loader rows")
    for item in patch:
        if not isinstance(item, Mapping):
            raise InputError(f"profile row must be a mapping, got {type(item).__name__}")
        inserted = item.get("insert")
        if inserted is not None:
            if not isinstance(inserted, list):
                raise InputError("profile `insert` must be a list")
            for row in inserted:
                if not isinstance(row, Mapping):
                    raise InputError("inserted row must be a mapping")
                yield dict(row)
        elif "id" in item or "name" in item:
            yield dict(item)


def _row_is_enabled(row: Mapping[str, Any]) -> bool:
    # 显式 `disabled: false` 或根本没写 disabled → 视为启用。
    return not bool(row.get("disabled", False))


def classify_multi_agent(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    by_id: dict[str, Mapping[str, Any]] = {}
    for row in rows:
        rid = row.get("id")
        if isinstance(rid, str):
            by_id.setdefault(rid, row)

    enabled: set[str] = set()
    disabled: set[str] = set()
    for rid in MULTI_AGENT_CORE:
        row = by_id.get(rid)
        if row is None:
            continue
        # 复合 patch 里同一 id 可能出现多次（覆盖语义）：最后一次生效。
        last = by_id[rid]
        if _row_is_enabled(last):
            enabled.add(rid)
        else:
            disabled.add(rid)

    for rid, row in by_id.items():
        if rid in MULTI_AGENT_CORE:
            continue
        if any(rid == p or rid.startswith(p) for p in MULTI_AGENT_PREFIXES):
            if _row_is_enabled(row):
                enabled.add(rid)

    unverified = [rid for rid in MULTI_AGENT_CORE if rid not in by_id]
    return {
        "enabled": bool(enabled),
        "enabled_ids": sorted(enabled),
        "explicitly_disabled": sorted(disabled),
        "unverified": sorted(unverified),
    }


def mcp_server_names(rows: Sequence[Mapping[str, Any]]) -> list[str]:
    names: list[str] = []
    for row in rows:
        plugin = row.get("name")
        if not isinstance(plugin, str) or plugin not in MCP_PLUGIN_NAMES:
            continue
        config = row.get("config")
        server = None
        if isinstance(config, Mapping):
            server = config.get("serverName") or config.get("server_name")
        server = server or row.get("serverName")
        if isinstance(server, str) and server:
            names.append(server)
    return names


def allowlist_server_names(allowlist: Any) -> list[str]:
    if not isinstance(allowlist, Mapping):
        raise InputError("allowlist must be a mapping with `servers`")
    servers = allowlist.get("servers")
    if servers is None:
        return []
    if not isinstance(servers, list):
        raise InputError("allowlist `servers` must be a list")
    names: list[str] = []
    for entry in servers:
        if isinstance(entry, Mapping) and isinstance(entry.get("name"), str):
            names.append(entry["name"])
    return names


# ----------------------------------------------------------------------
# 门禁判定
# ----------------------------------------------------------------------


def resolve_evidence(path: str, repo_root: Path) -> Path | None:
    candidate = Path(path)
    options: list[Path] = []
    if candidate.is_absolute():
        options.append(candidate)
    else:
        options.extend([repo_root / candidate, HARNESS_ROOT / candidate])
    for opt in options:
        if opt.exists():
            return opt
    return None


def _violation(code: str, detail: str, *, gate: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"code": code, "detail": detail}
    if gate is not None:
        out["gate"] = gate
    return out


def _gate_block(gating: Mapping[str, Any], gate: str) -> Mapping[str, Any] | None:
    gates = gating.get("gates")
    if not isinstance(gates, Mapping):
        return None
    block = gates.get(gate)
    return block if isinstance(block, Mapping) else None


def _check_evidence(
    block: Mapping[str, Any],
    gate: str,
    repo_root: Path,
    violations: list[dict[str, Any]],
) -> bool:
    evidence = block.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        violations.append(
            _violation(
                "EVIDENCE_MISSING",
                f"gate {gate} must list at least one evidence file",
                gate=gate,
            )
        )
        return False
    ok = True
    for item in evidence:
        if not isinstance(item, str) or not item.strip():
            violations.append(
                _violation("EVIDENCE_MISSING", f"gate {gate} has an empty evidence entry", gate=gate)
            )
            ok = False
            continue
        if resolve_evidence(item, repo_root) is None:
            violations.append(
                _violation("EVIDENCE_MISSING", f"gate {gate} evidence not found: {item}", gate=gate)
            )
            ok = False
    return ok


def _int_env(env: Mapping[str, str], key: str) -> int | None:
    raw = env.get(key)
    if raw is None or str(raw).strip() == "":
        return None
    try:
        value = int(str(raw).strip())
    except ValueError:
        return None
    return value


G1_IMPL_MARKERS: tuple[str, ...] = (
    "DENY_FINISH_SUBAGENT",
    "GOV_G1_FINISH_TOOLS",
    "subagentLineage",
)
G3_IMPL_MARKERS: tuple[str, ...] = (
    "GOV_G3_ROOT_SCOPE",
    "root_session_id",
)


def implementation_markers(l1_source: str | None) -> dict[str, Any]:
    """检查 L1 源码里是否**真的实现了** G1/G3（T38）。

    只写 gating.yaml 声明不再能通过：检查器要求源码里存在拦截入口与按 root 记
    账的标记（`DENY_FINISH_SUBAGENT`/`GOV_G1_FINISH_TOOLS`/`subagentLineage`、
    `GOV_G3_ROOT_SCOPE`/`root_session_id`）。
    """
    src = l1_source or ""
    missing_g1 = [m for m in G1_IMPL_MARKERS if m not in src]
    missing_g3 = [m for m in G3_IMPL_MARKERS if m not in src]
    return {
        "g1_implemented": not missing_g1,
        "g3_implemented": not missing_g3,
        "g1_missing": missing_g1,
        "g3_missing": missing_g3,
    }


def evaluate_gates(
    *,
    gating: Mapping[str, Any] | None,
    env: Mapping[str, str],
    repo_root: Path,
    l1_source: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    gates: dict[str, Any] = {}
    violations: list[dict[str, Any]] = []
    impl = implementation_markers(l1_source)
    checks: dict[str, Any] = {
        "policy_same_file": False,
        "defer_approval": False,
        "deny_limits": False,
        "audit_path": False,
        "g1_implemented": impl["g1_implemented"],
        "g3_implemented": impl["g3_implemented"],
    }

    if gating is None:
        violations.append(
            _violation(
                "GATING_REQUIRED",
                "multi-agent rows are enabled but no gating config was provided "
                "(expected doc/design/gating.yaml with four attested gates)",
            )
        )
        for gate in GATE_IDS:
            gates[gate] = {"ok": False, "reasons": ["gating config missing"]}
        return gates, violations, checks

    for gate in GATE_IDS:
        block = _gate_block(gating, gate)
        reasons: list[str] = []
        ok = True
        if block is None:
            ok = False
            reasons.append("gate block missing")
        elif block.get("satisfied") is not True:
            ok = False
            reasons.append("satisfied is not true")

        if block is not None:
            # 每项门禁都要有可核对的证据文件
            if not _check_evidence(block, gate, repo_root, violations):
                ok = False
                reasons.append("evidence missing")

        if gate == "finish_orchestrator_only" and block is not None:
            denylist = block.get("finish_tool_denylist")
            entries = [
                str(x).strip().lower()
                for x in (denylist if isinstance(denylist, list) else [])
                if isinstance(x, str)
            ]
            has_plain = "finish" in entries
            has_mcp = any(e.endswith("__finish") for e in entries)
            if not (has_plain and has_mcp):
                ok = False
                reasons.append("finish_tool_denylist must contain `finish` and an `*__finish` entry")
                violations.append(
                    _violation(
                        "FINISH_DENYLIST_INCOMPLETE",
                        "finish_tool_denylist must contain `finish` and an `*__finish` entry",
                        gate=gate,
                    )
                )

        if gate == "unified_policy":
            policy_raw = env.get("GOV_POLICY_JSON", "").strip()
            approval_raw = env.get("GOV_APPROVAL_POLICY_JSON", "").strip()
            policy = Path(policy_raw) if policy_raw else None
            approval = Path(approval_raw) if approval_raw else None
            if policy is None or not policy.exists():
                ok = False
                reasons.append("GOV_POLICY_JSON missing or not a file")
                violations.append(
                    _violation("POLICY_MISSING", "GOV_POLICY_JSON missing or not a file", gate=gate)
                )
            if approval is None or not approval.exists():
                ok = False
                reasons.append("GOV_APPROVAL_POLICY_JSON missing or not a file")
                violations.append(
                    _violation(
                        "POLICY_MISSING",
                        "GOV_APPROVAL_POLICY_JSON missing or not a file",
                        gate=gate,
                    )
                )
            if policy is not None and approval is not None and policy.exists() and approval.exists():
                same_path = policy.resolve() == approval.resolve()
                same_hash = sha256_file(policy) == sha256_file(approval)
                checks["policy_same_file"] = bool(same_path and same_hash)
                if not same_path or not same_hash:
                    ok = False
                    reasons.append("L1 and L2 do not read the same policy file (realpath/sha256 differ)")
                    violations.append(
                        _violation(
                            "POLICY_SPLIT",
                            "L1/L2 must read the same policy file (realpath and sha256)",
                            gate=gate,
                        )
                    )
            if env.get("GOV_DEFER_APPROVAL", "").strip() != "1":
                ok = False
                reasons.append("GOV_DEFER_APPROVAL must be '1'")
                violations.append(
                    _violation("DEFER_APPROVAL_MISSING", "GOV_DEFER_APPROVAL must be '1'", gate=gate)
                )
            checks["defer_approval"] = env.get("GOV_DEFER_APPROVAL", "").strip() == "1"

        if gate == "root_scope_budget" and block is not None:
            max_calls = _int_env(env, "GOV_MAX_TOOL_CALLS")
            max_denies = _int_env(env, "GOV_MAX_DENIES")
            if max_calls is None or max_calls <= 0:
                ok = False
                reasons.append("GOV_MAX_TOOL_CALLS must be a positive integer")
                violations.append(
                    _violation(
                        "CALL_LIMIT_MISSING",
                        "GOV_MAX_TOOL_CALLS must be a positive integer",
                        gate=gate,
                    )
                )
            if max_denies is None or max_denies <= 0:
                ok = False
                reasons.append("GOV_MAX_DENIES must be a positive integer")
                violations.append(
                    _violation(
                        "DENY_LIMIT_MISSING",
                        "GOV_MAX_DENIES must be a positive integer",
                        gate=gate,
                    )
                )
            checks["deny_limits"] = bool(max_calls and max_calls > 0 and max_denies and max_denies > 0)
            scope = str(block.get("budget_scope", "")).strip().lower()
            if scope != "root":
                ok = False
                reasons.append("budget_scope must be 'root'")
                violations.append(
                    _violation(
                        "BUDGET_SCOPE_NOT_ROOT",
                        "gates.root_scope_budget.budget_scope must be 'root'",
                        gate=gate,
                    )
                )

        if gate == "audit_correlation" and block is not None:
            audit_path = env.get("GOV_EXEC_AUDIT_PATH", "").strip()
            if not audit_path:
                ok = False
                reasons.append("GOV_EXEC_AUDIT_PATH must be set")
                violations.append(
                    _violation("AUDIT_PATH_MISSING", "GOV_EXEC_AUDIT_PATH must be set", gate=gate)
                )
            checks["audit_path"] = bool(audit_path)
            fields = block.get("audit_fields")
            field_set = {str(x).strip() for x in fields} if isinstance(fields, list) else set()
            missing = [f for f in MANDATORY_AUDIT_FIELDS if f not in field_set]
            if missing:
                ok = False
                reasons.append("audit_fields missing: " + ", ".join(missing))
                violations.append(
                    _violation(
                        "AUDIT_FIELDS_INCOMPLETE",
                        "audit_fields missing: " + ", ".join(missing),
                        gate=gate,
                    )
                )

        # T38：门禁必须**有实现**，不能只有 gating.yaml 里的声明。
        if gate == "finish_orchestrator_only" and not impl["g1_implemented"]:
            ok = False
            missing = ", ".join(impl["g1_missing"])
            reasons.append(f"G1 not implemented in L1 (missing: {missing})")
            violations.append(
                _violation(
                    "G1_NOT_IMPLEMENTED",
                    "L1 pre-execute must implement finish interception "
                    f"(missing markers: {missing})",
                    gate=gate,
                )
            )

        if gate == "root_scope_budget" and not impl["g3_implemented"]:
            ok = False
            missing = ", ".join(impl["g3_missing"])
            reasons.append(f"G3 not implemented in L1 (missing: {missing})")
            violations.append(
                _violation(
                    "G3_NOT_IMPLEMENTED",
                    "L1 pre-execute must implement root-scoped accounting "
                    f"(missing markers: {missing})",
                    gate=gate,
                )
            )

        gates[gate] = {"ok": ok, "reasons": reasons}

        # 兜底：任何"没通过但没留下违规"的情况都要落一条违规，
        # 否则 report.ok 会被误算成通过（fail-open）。
        if not ok and not any(v.get("gate") == gate for v in violations):
            violations.append(
                _violation(
                    "GATE_UNSATISFIED",
                    "; ".join(reasons) if reasons else "gate not satisfied",
                    gate=gate,
                )
            )

    return gates, violations, checks


def check_profile(
    *,
    profile_path: Path,
    allowlist_path: Path | None,
    gating_path: Path | None,
    env_file: Path | None,
    repo_root: Path,
    l1_source_path: Path | None = None,
) -> dict[str, Any]:
    patch = load_yaml(profile_path, what="profile")
    rows = list(iter_rows(patch))
    multi_agent = classify_multi_agent(rows)

    violations: list[dict[str, Any]] = []
    checks: dict[str, Any] = {"mcp_allowlisted": True}

    # 供应链：profile 里的 MCP server 必须在 allowlist 内
    servers = mcp_server_names(rows)
    if allowlist_path is not None:
        allowlist = load_yaml(allowlist_path, what="allowlist")
        allowed = set(allowlist_server_names(allowlist))
        unauthorized = sorted({s for s in servers if s not in allowed})
        checks["mcp_allowlisted"] = not unauthorized
        for name in unauthorized:
            violations.append(
                _violation("UNAUTHORIZED_SERVER", f"profile mounts MCP server not in allowlist: {name}")
            )
    else:
        checks["mcp_allowlisted"] = None

    env: dict[str, str] = {}
    if env_file is not None:
        env = parse_env_file(env_file)

    l1_source = None
    if l1_source_path is not None and l1_source_path.exists():
        l1_source = l1_source_path.read_text(encoding="utf-8", errors="replace")
    impl = implementation_markers(l1_source)

    gates: dict[str, Any] = {}
    if multi_agent["enabled"]:
        gating: Mapping[str, Any] | None = None
        if gating_path is not None:
            loaded = load_yaml(gating_path, what="gating config")
            if not isinstance(loaded, Mapping):
                raise InputError("gating config must be a mapping")
            gating = loaded
        gates, gate_violations, gate_checks = evaluate_gates(
            gating=gating, env=env, repo_root=repo_root, l1_source=l1_source
        )
        violations.extend(gate_violations)
        checks.update(gate_checks)
    else:
        for gate in GATE_IDS:
            gates[gate] = {"ok": True, "reasons": ["multi-agent disabled"]}
        checks["g1_implemented"] = impl["g1_implemented"]
        checks["g3_implemented"] = impl["g3_implemented"]

    violations.sort(key=lambda v: (v.get("code", ""), v.get("gate", ""), v.get("detail", "")))

    return {
        "ok": not violations,
        "profile": _norm_path(profile_path),
        "allowlist": _norm_path(allowlist_path) if allowlist_path else None,
        "gating": _norm_path(gating_path) if gating_path else None,
        "env_file": _norm_path(env_file) if env_file else None,
        "multi_agent": multi_agent,
        "mcp_servers": servers,
        "gates": gates,
        "checks": checks,
        "violations": violations,
    }


# ----------------------------------------------------------------------
# 输出
# ----------------------------------------------------------------------


def render_human(report: Mapping[str, Any], *, explain: bool) -> str:
    lines: list[str] = []
    ma = report["multi_agent"]
    if ma["enabled"]:
        lines.append(f"[gating] multi-agent ENABLED rows: {', '.join(ma['enabled_ids'])}")
    else:
        lines.append("[gating] multi-agent disabled (all rows explicitly off or absent)")
    if ma["unverified"]:
        lines.append(f"[gating] not present in profile (unverified): {', '.join(ma['unverified'])}")

    for gate in GATE_IDS:
        info = report["gates"].get(gate, {})
        state = "OK" if info.get("ok") else "FAIL"
        lines.append(f"  - {gate}: {state}")
        if explain or not info.get("ok"):
            for reason in info.get("reasons", []):
                lines.append(f"      · {reason}")

    if explain:
        for key in sorted(report["checks"]):
            lines.append(f"  check {key} = {report['checks'][key]}")

    if report["violations"]:
        lines.append(f"[gating] FAIL ({len(report['violations'])} violation(s))")
        for v in report["violations"]:
            gate = f" [{v['gate']}]" if v.get("gate") else ""
            lines.append(f"  - {v['code']}{gate}: {v['detail']}")
    else:
        lines.append("[gating] PASS")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Multi-Agent 放开门禁检查（T-23）。全关 → PASS；启用则四项门禁必须齐备。"
    )
    parser.add_argument("--profile", required=True, help="DSH cordis patch YAML")
    parser.add_argument(
        "--allowlist",
        default=str(HARNESS_ROOT / "supply" / "allowlist.yaml"),
        help="MCP 供应链 allowlist（默认 harness-v1/supply/allowlist.yaml）",
    )
    parser.add_argument("--gating", default=None, help="gating attestation YAML（启用多 Agent 时必需）")
    parser.add_argument("--env-file", default=None, help="dotenv 形式运行期 env（校验 G2/G3/G4）")
    parser.add_argument("--repo-root", default=str(DEFAULT_REPO_ROOT), help="证据路径解析根")
    parser.add_argument(
        "--l1-source",
        default=str(HARNESS_ROOT / "plugins" / "gov-pre-execute" / "lib" / "index.js"),
        help="L1 pre-execute 源码（校验 G1/G3 是否真的实现，而非只有声明）",
    )
    parser.add_argument("--explain", action="store_true", help="打印每项判定依据")
    parser.add_argument("--json", action="store_true", help="只输出 JSON 报告")
    parser.add_argument("--report", default=None, help="把 report.json 写到该路径")
    args = parser.parse_args(argv)

    profile_path = Path(args.profile)
    allowlist_path = Path(args.allowlist) if args.allowlist else None
    gating_path = Path(args.gating) if args.gating else None
    env_file = Path(args.env_file) if args.env_file else None
    repo_root = Path(args.repo_root)

    try:
        report = check_profile(
            profile_path=profile_path,
            allowlist_path=allowlist_path,
            gating_path=gating_path,
            env_file=env_file,
            repo_root=repo_root,
            l1_source_path=Path(args.l1_source) if args.l1_source else None,
        )
    except InputError as exc:
        print(f"[gating] INPUT-ERROR (fail-closed): {exc}", file=sys.stderr)
        return EXIT_INPUT

    if args.report:
        Path(args.report).write_text(
            json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(render_human(report, explain=args.explain))

    return EXIT_OK if report["ok"] else EXIT_VIOLATION


if __name__ == "__main__":
    sys.exit(main())
