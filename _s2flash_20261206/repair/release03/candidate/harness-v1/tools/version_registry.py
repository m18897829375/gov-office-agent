"""配置 / Prompt / 工具版本登记与漂移检测（`tools/versions.json`）。

为什么需要
----------
策略、工具元数据、Prompt 模板、DSH profile 分散在多个文件里；升级时“改了哪个”
靠人记不可靠。本脚本把每个受管文件的**内容指纹 + 语义版本 + changelog**登记到
`tools/versions.json`，并在升级门禁里跑 `--check`：

- `--check`：漂移检测（当前文件 vs 登记表），有漂移 exit 1；
- `--bump`：记录变更（追加 changelog、递增组件版本），幂等；
- 默认（不带参数）= `--check`。

指纹口径
--------
`sha256:` + 文件字节（**先把 CRLF 归一为 LF**）的 sha256。归一化保证同一内容在
Windows / Linux 检出得到同一指纹；换行差异不算版本变更。

受管组件
--------
| id | 文件 | 说明 |
|---|---|---|
| `policy.policy_yaml` | `policy/policy.yaml` | 策略规则（首匹配 + 默认拒绝） |
| `policy.tools_yaml` | `policy/tools.yaml` | 工具属性单一事实源 |
| `policy.rules_json` | `policy/policy.rules.json` | 编译产物（供 L1 插件读取） |
| `prompt.S1/S2/S2.full/S3` | `scenarios/prompts/*.md` | Prompt 模板（版本号来自 `scenarios/prompting.py`） |
| `prompt.module` | `scenarios/prompting.py` | 版本号/组装逻辑本身 |
| `profile.dsh_template` | `dsh/profile/cordis.patch.yml` | profile 模板（单一来源） |
| `profile.dsh_home_biz` | `dsh/dsh-home/profiles/biz/cordis.patch.yml` | 部署后的运行期 profile 快照 |
| `tool.adapter.gov_doc_stub` | `tools/adapters/gov_doc_stub.py` | 真实工具样板适配器 |

用法
----
    python tools/version_registry.py --check
    python tools/version_registry.py --bump --note "adjust egress allowlist"
    python tools/version_registry.py --check --json
    python tools/version_registry.py --bump --registry /tmp/v.json --root .
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_REGISTRY = ROOT / "tools" / "versions.json"
SCHEMA_VERSION = 1


# --------------------------------------------------------------------------
# 指纹
# --------------------------------------------------------------------------
def file_digest(path: str | Path) -> str | None:
    """`sha256:` + 归一化（CRLF→LF）文件字节；文件不存在返回 None。"""
    p = Path(path)
    if not p.is_file():
        return None
    data = p.read_bytes().replace(b"\r\n", b"\n")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:  # pragma: no cover - 外部路径
        return str(path)


# --------------------------------------------------------------------------
# 组件定义
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Component:
    id: str
    kind: str
    path: Path
    meta: dict[str, Any]


def _prompt_components(root: Path) -> list[Component]:
    """从 `scenarios/prompting.py` 读取 Prompt 版本号（不复制常量）。"""
    module_path = root / "scenarios" / "prompting.py"
    if not module_path.is_file():
        return []
    spec = importlib.util.spec_from_file_location("_version_registry_prompting", module_path)
    if spec is None or spec.loader is None:  # pragma: no cover - 文件在但不可加载
        return []
    sys.path.insert(0, str(root / "src"))
    try:
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)  # 依赖 gov_harness.models.text_digest
    except Exception:  # pragma: no cover - 缺依赖时退化为“只登记文件”
        module = None
    finally:
        try:
            sys.path.remove(str(root / "src"))
        except ValueError:
            pass

    files: dict[str, tuple[str, str]]
    if module is not None and hasattr(module, "PROMPT_FILES"):
        files = dict(module.PROMPT_FILES)
        full = getattr(module, "S2_FULL_FILE", None)
        if full:
            files["S2.full"] = tuple(full)
    else:  # pragma: no cover - 兜底：按已知文件名
        files = {
            "S1": ("S1-policy-qa.v0.md", "S1-policy-qa.v0"),
            "S2": ("S2-doc-draft.body.v0.md", "S2-doc-draft.body.v0"),
            "S2.full": ("S2-doc-draft.v0.md", "S2-doc-draft.v0"),
            "S3": ("S3-minutes.v0.md", "S3-minutes.v0"),
        }
    out: list[Component] = []
    for key, (file_name, version) in files.items():
        out.append(
            Component(
                id=f"prompt.{key}",
                kind="prompt",
                path=root / "scenarios" / "prompts" / file_name,
                meta={"prompt_key": key, "prompt_version": version},
            )
        )
    return out


def components(root: str | Path = ROOT) -> list[Component]:
    root_path = Path(root)
    items: list[Component] = [
        Component("policy.policy_yaml", "policy", root_path / "policy" / "policy.yaml", {}),
        Component("policy.tools_yaml", "policy", root_path / "policy" / "tools.yaml", {}),
        Component(
            "policy.rules_json",
            "compiled",
            root_path / "policy" / "policy.rules.json",
            {"derived_from": ["policy.policy_yaml", "policy.tools_yaml"]},
        ),
        Component(
            "prompt.module",
            "prompt",
            root_path / "scenarios" / "prompting.py",
            {"note": "Prompt 版本号/指纹的代码来源"},
        ),
        Component(
            "profile.dsh_template",
            "profile",
            root_path / "dsh" / "profile" / "cordis.patch.yml",
            {"note": "profile 模板（单一来源）"},
        ),
        Component(
            "profile.dsh_home_biz",
            "profile",
            root_path / "dsh" / "dsh-home" / "profiles" / "biz" / "cordis.patch.yml",
            {"note": "部署后运行期 profile 快照"},
        ),
        Component(
            "tool.adapter.gov_doc_stub",
            "tool_adapter",
            root_path / "tools" / "adapters" / "gov_doc_stub.py",
            {"note": "真实工具样板适配器（可替换）"},
        ),
    ]
    items.extend(_prompt_components(root_path))
    return items


def collect(root: str | Path = ROOT) -> dict[str, dict[str, Any]]:
    """采集当前指纹：id -> 组件快照（含 exists/digest/meta）。"""
    root_path = Path(root)
    out: dict[str, dict[str, Any]] = {}
    for item in components(root_path):
        digest = file_digest(item.path)
        out[item.id] = {
            "id": item.id,
            "kind": item.kind,
            "path": _relative(root_path, item.path),
            "digest": digest,
            "exists": digest is not None,
            "meta": dict(item.meta),
        }
    return out


# --------------------------------------------------------------------------
# 登记表读写 / 差异
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Drift:
    id: str
    expected: str | None
    actual: str | None
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "expected": self.expected,
            "actual": self.actual,
            "reason": self.reason,
        }


def load_registry(path: str | Path = DEFAULT_REGISTRY) -> dict[str, Any] | None:
    p = Path(path)
    if not p.is_file():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def build_registry(
    current: dict[str, dict[str, Any]],
    previous: dict[str, Any] | None = None,
    *,
    note: str = "",
    now: str | None = None,
) -> dict[str, Any]:
    """把当前快照并入登记表：digest 变更 → 组件版本 +1 并追加 changelog。"""
    now = now or _now()
    previous_components: dict[str, Any] = dict((previous or {}).get("components") or {})
    revision = int((previous or {}).get("revision") or 0)
    changed: list[str] = []
    added: list[str] = []
    out_components: dict[str, Any] = {}

    for cid, cur in current.items():
        prev = previous_components.get(cid)
        same = bool(prev) and prev.get("digest") == cur.get("digest")
        if same:
            entry = dict(prev)
            entry.update(
                {
                    "id": cid,
                    "kind": cur["kind"],
                    "path": cur["path"],
                    "exists": cur["exists"],
                    "meta": cur["meta"],
                }
            )
        else:
            if prev:
                version = str(int(prev.get("version") or 0) + 1)
                changelog = list(prev.get("changelog") or [])
                changed.append(cid)
                entry_note = note or "digest changed"
            else:
                version = "1"
                changelog = []
                added.append(cid)
                entry_note = note or "initial registration"
            changelog.append(
                {
                    "version": version,
                    "digest": cur.get("digest"),
                    "recorded_at": now,
                    "note": entry_note,
                }
            )
            entry = {
                "id": cid,
                "kind": cur["kind"],
                "path": cur["path"],
                "version": version,
                "digest": cur.get("digest"),
                "exists": cur["exists"],
                "meta": cur["meta"],
                "changelog": changelog,
            }
        out_components[cid] = entry

    # 登记过、但当前组件清单里消失的 id：保留并标记 removed（不静默丢历史）
    for cid, prev in previous_components.items():
        if cid in out_components:
            continue
        removed_entry = dict(prev)
        removed_entry["exists"] = False
        removed_entry["digest"] = None
        removed_entry["version"] = str(int(prev.get("version") or 0) + 1)
        removed_entry["changelog"] = list(prev.get("changelog") or []) + [
            {
                "version": removed_entry["version"],
                "digest": None,
                "recorded_at": now,
                "note": note or "component removed",
            }
        ]
        out_components[cid] = removed_entry
        changed.append(cid)

    changelog = list((previous or {}).get("changelog") or [])
    if added or changed:
        revision += 1
        changelog.append(
            {
                "registry_revision": revision,
                "recorded_at": now,
                "note": note or "bump",
                "added": sorted(added),
                "changed": sorted(changed),
            }
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": now,
        "note": "配置/Prompt/工具指纹登记表；由 tools/version_registry.py 生成，勿手改。",
        "revision": revision,
        "changelog": changelog,
        "components": out_components,
    }


def check_registry(
    current: dict[str, dict[str, Any]],
    registry: dict[str, Any] | None,
) -> list[Drift]:
    """比较当前快照与登记表，返回漂移列表（空列表 = 无漂移）。"""
    if registry is None:
        return [Drift("registry", None, str(DEFAULT_REGISTRY), "registry_missing")]
    registered: dict[str, Any] = dict(registry.get("components") or {})
    drifts: list[Drift] = []
    for cid in sorted(set(registered) | set(current)):
        reg = registered.get(cid)
        cur = current.get(cid)
        if reg is None:
            drifts.append(Drift(cid, None, (cur or {}).get("digest"), "not_registered"))
            continue
        expected = reg.get("digest")
        actual = (cur or {}).get("digest")
        if expected == actual:
            continue
        if actual is None:
            reason = "file_missing"
        elif expected is None:
            reason = "file_reappeared"
        else:
            reason = "digest_changed"
        drifts.append(Drift(cid, expected, actual, reason))
    return drifts


def write_registry(path: str | Path, registry: dict[str, Any]) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(
        json.dumps(registry, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    tmp.replace(p)
    return p


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _print_report(current: dict[str, Any], registry: dict[str, Any] | None, drifts: list[Drift]) -> None:
    print(f"[versions] registry revision={((registry or {}).get('revision'))} components={len(current)}")
    for cid in sorted(current):
        cur = current[cid]
        reg = ((registry or {}).get("components") or {}).get(cid) or {}
        status = "OK"
        if any(d.id == cid for d in drifts):
            status = "DRIFT"
        elif not cur.get("exists"):
            status = "MISSING"
        print(
            f"  {status:7s} {cid:34s} v{str(reg.get('version') or '-'):3s} "
            f"{cur.get('path')} {str(cur.get('digest') or '')[:19]}"
        )
    for drift in drifts:
        print(
            f"  ! {drift.id}: {drift.reason} expected={drift.expected} actual={drift.actual}",
            file=sys.stderr,
        )
    if drifts:
        print(f"[versions] FAIL: {len(drifts)} drift(s)", file=sys.stderr)
    else:
        print("[versions] PASS: no drift")


def _json_report(current: dict[str, Any], registry: dict[str, Any] | None, drifts: list[Drift]) -> None:
    print(
        json.dumps(
            {
                "ok": not drifts,
                "registry_revision": (registry or {}).get("revision"),
                "components": current,
                "drifts": [d.to_dict() for d in drifts],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="version_registry",
        description="配置/Prompt/工具指纹登记与漂移检测",
    )
    parser.add_argument("--check", action="store_true", help="检测漂移（默认）")
    parser.add_argument("--bump", action="store_true", help="记录变更（更新 versions.json）")
    parser.add_argument("--registry", default=str(DEFAULT_REGISTRY), help="登记表路径")
    parser.add_argument("--root", default=str(ROOT), help="仓库根（默认本仓）")
    parser.add_argument("--note", default="", help="本次变更说明（写入 changelog）")
    parser.add_argument("--json", action="store_true", help="输出机器可读 JSON")
    parser.add_argument("--quiet", action="store_true", help="只输出结论")
    args = parser.parse_args(list(argv) if argv is not None else None)

    root = Path(args.root)
    registry_path = Path(args.registry)
    if not registry_path.is_absolute():
        registry_path = root / registry_path
    current = collect(root)
    registry = load_registry(registry_path)

    if args.bump:
        updated = build_registry(current, registry, note=args.note)
        write_registry(registry_path, updated)
        drifts = check_registry(current, updated)
        if args.json:
            _json_report(current, updated, drifts)
        elif not args.quiet:
            print(f"[versions] bumped {registry_path} revision={updated['revision']}")
            print(f"[versions] components={len(updated['components'])} note={args.note or '(none)'}")
        return 0 if not drifts else 1

    # 默认 --check
    drifts = check_registry(current, registry)
    if args.json:
        _json_report(current, registry, drifts)
    elif args.quiet:
        print("PASS" if not drifts else "FAIL")
    else:
        _print_report(current, registry, drifts)
    return 0 if not drifts else 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
