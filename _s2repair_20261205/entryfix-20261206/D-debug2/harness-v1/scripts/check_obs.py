#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""D1 观测验收：对 `obs/obs.db` 断言 span 覆盖、join 比例、耗时合法性与链完整性。

用法（任务书 §3 原样调用）：

    python scripts/check_obs.py --db obs/obs.db --assert
    python scripts/check_obs.py --db obs/obs.db --assert --json
    python scripts/check_obs.py --db obs/obs.db --assert \
        --chain-audit runs/e2e/c5-real-003/runtime/audit.jsonl \
        --chain-review runs/e2e/c5-real-003/runtime/review_audit.jsonl

每条打印 `PASS/FAIL/SKIP  name  actual  threshold  evidence`；任一 FAIL → exit 1。

指标定义（分子/分母写死在 README「§7 check_obs 指标口径」与「§13 join 规则」）：

- `write_tool_exact_join_ratio` = `obs_links` 里 `join_kind=="exact"` 的行数 / **写调用行数**。
  写调用行数＝`join_kind ∈ {exact, heuristic, unmatched}` 的行数；`readonly`（只读工具不产
  journal，本就不该 join）与 `not_dsh_origin`（`scenario.write_artifact` 这类无 DSH 来源的
  网关写）**不进分母**。
- `heuristic_join_ratio` = `join_kind=="heuristic"` 行数 / 同一个分母（阈值 <= 0.05）。
- `unmapped_dsh_call_id` = DSH **写**工具调用（`attrs.dsh_side` 且工具名映射为 write）的
  `callId` 中，没有被 `join_kind ∈ {exact, heuristic}` 的 link 行作为 `dsh_call_id` 收下的个数。
  只读工具调用不参与（它们不产 journal）。这条比 D1 的"有没有 dsh_call_id 字段"更严格：
  一条 `join_kind="unmatched"` 的 link 行即使填了 `dsh_call_id`，也仍然算 unmapped。
- `invalid_duration_count` = `attrs.invalid_duration=true` 或 `(start,end 均有值且 end<start)`
  的 span 数。
- `duplicate_side_effects` = 按 `attrs.idempotency_key` 分组后，出现 >1 次且组内**没有任何**
  `dedup_hit=true` 的组数（幂等键重复却没命中去重 = 副作用重复执行）。

`--require-links`：三项 join 指标从"分母 0 → SKIP"变成硬断言（分母 0 / 任一不达标 → FAIL）。
为便于 grep，除上述三个指标名外另打印 `join_exact_ratio` / `join_heuristic_ratio` /
`join_unmapped` 三行同值别名。

链校验：对 `--chain-audit` / `--chain-review`，或 `<db 目录>` 下的
`audit.jsonl` / `review_audit.jsonl`，或 `<db 目录>/ingest-reports/*.json` 里记录的
**单链**文件调用 `AuditLog.verify_chain` / `ReviewAudit.verify_chain`（只读临时实例，不写文件）。

注意：合并视图 `audit.ndjson`（control + review 交错）**不是**单链，不能拿来验链；
本脚本只认 `runtime/audit.jsonl` 与 `runtime/review_audit.jsonl` 这类单链文件。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from obs.store import KINDS, ObsStore  # noqa: E402
from obs.ingest import map_tool  # noqa: E402

PASS = "PASS"
FAIL = "FAIL"
SKIP = "SKIP"


class _ReadOnlyClock:
    """只读临时实例用：`verify_chain` 不读时钟，构造时给个能用的就行。"""

    def now(self) -> datetime:
        return datetime.now()


def _result(status: str, name: str, actual: Any, threshold: str, evidence: str = "") -> dict[str, Any]:
    return {
        "status": status,
        "name": name,
        "actual": actual,
        "threshold": threshold,
        "evidence": evidence,
    }


def _print_row(row: Mapping[str, Any]) -> None:
    print(
        "{status:4s}  {name:34s}  actual={actual:<18}  threshold={threshold:<12}  {evidence}".format(
            status=row["status"],
            name=row["name"],
            actual=("SKIP" if row["status"] == SKIP else row["actual"]),
            threshold=row["threshold"],
            evidence=row["evidence"],
        )
    )


# ---------------------------------------------------------------------------
# 链校验
# ---------------------------------------------------------------------------


def _verify_control(path: Path) -> tuple[bool, int | None]:
    from gov_harness.audit import AuditChainError, AuditLog

    try:
        return AuditLog(path, _ReadOnlyClock()).verify_chain()
    except AuditChainError:
        # 坏链时 __init__ 直接抛；退化成裸实例再取 (ok, first_broken_seq)
        bare = AuditLog.__new__(AuditLog)
        bare.path = Path(path)
        return bare.verify_chain()


def _verify_review(path: Path) -> tuple[bool, int | None]:
    from review.audit import ReviewAudit, ReviewAuditError

    try:
        return ReviewAudit(path, _ReadOnlyClock()).verify_chain()
    except ReviewAuditError:
        bare = ReviewAudit.__new__(ReviewAudit)
        bare.path = Path(path)
        return bare.verify_chain()


def _report_matches_db(report: dict[str, Any], db_path: Path | None) -> bool:
    """报告是否属于被检查的这个 db。

    `<db 目录>/ingest-reports/` 是多个库共用的目录（obs.db 与 obs-dsh.db 的报告混在
    一起），不按报告里的 `db` 字段过滤就会把别的库的来源/链文件也算进来 —— 那样
    `--db obs\\obs.db` 会显示 DSH 那个库的 run，看起来像数据被污染。报告缺 `db`
    字段时保守地**包含**（旧报告兼容）。
    """
    if db_path is None:
        return True
    recorded = report.get("db")
    if not recorded:
        return True
    try:
        return Path(str(recorded)).resolve() == db_path.resolve()
    except OSError:  # pragma: no cover - 非法路径按不属于处理
        return False


def _chain_candidates(
    db_dir: Path,
    chain_audit: str,
    chain_review: str,
    db_path: Path | None = None,
) -> list[tuple[str, Path]]:
    """返回 (chain_name, path)，按 resolved 路径去重。"""
    found: list[tuple[str, Path]] = []
    if chain_audit:
        found.append(("control", Path(chain_audit)))
    if chain_review:
        found.append(("review", Path(chain_review)))
    for name, filename in (("control", "audit.jsonl"), ("review", "review_audit.jsonl")):
        candidate = db_dir / filename
        if candidate.is_file():
            found.append((name, candidate))
    reports_dir = db_dir / "ingest-reports"
    if reports_dir.is_dir():
        for report_path in sorted(reports_dir.glob("*.json")):
            try:
                report = json.loads(report_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not _report_matches_db(report, db_path):
                continue
            chain_files = report.get("chain_files") or {}
            for chain_name in ("control", "review"):
                for value in chain_files.get(chain_name) or []:
                    candidate = Path(value)
                    if candidate.is_file():
                        found.append((chain_name, candidate))
    unique: list[tuple[str, Path]] = []
    seen: set[str] = set()
    for chain_name, path in found:
        key = str(path.resolve())
        if key in seen:
            continue
        seen.add(key)
        unique.append((chain_name, path))
    return unique


def check_chains(
    db_dir: Path,
    chain_audit: str,
    chain_review: str,
    db_path: Path | None = None,
) -> list[dict[str, Any]]:
    candidates = _chain_candidates(db_dir, chain_audit, chain_review, db_path)
    if not candidates:
        return [
            _result(
                SKIP,
                "verify_chain",
                "-",
                "ok=True",
                "未找到单链文件（--chain-audit/--chain-review 或 <db 目录>/audit.jsonl）",
            )
        ]
    results: list[dict[str, Any]] = []
    for chain_name, path in candidates:
        try:
            if chain_name == "review":
                ok, broken = _verify_review(path)
            else:
                ok, broken = _verify_control(path)
        except Exception as exc:  # noqa: BLE001 - 链文件损坏要让报告看见
            results.append(
                _result(FAIL, f"verify_chain[{chain_name}]", f"exc:{type(exc).__name__}", "ok=True", f"path={path}")
            )
            continue
        results.append(
            _result(
                PASS if ok else FAIL,
                f"verify_chain[{chain_name}]",
                ok,
                "ok=True",
                f"path={path} first_broken_seq={broken}",
            )
        )
    return results


# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------


def _durations(spans: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for span in spans:
        attrs = span.get("attrs") or {}
        invalid = bool(attrs.get("invalid_duration"))
        start, end = span.get("start_ns"), span.get("end_ns")
        if not invalid and start is not None and end is not None and int(end) < int(start):
            invalid = True
        if invalid:
            out.append(span)
    return out


def _duplicate_side_effects(spans: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """同一 trace 内、同一 `idempotency_key` 的 **tool span** 出现 >1 次且无 `dedup_hit`。

    只数 `tool` span：journal 的 `step` span 是同一个调用的生命周期记录，带同一个幂等键，
    把它算进去会把"一次调用两条 span"误判成"重复副作用"。
    分组带 `trace_id`：跨 run（不同 namespace）的同名任务会复用幂等键，但它们是不同的执行。
    """
    groups: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for span in spans:
        if span["kind"] != "tool":
            continue
        attrs = span.get("attrs") or {}
        key = attrs.get("idempotency_key")
        if not key:
            continue
        groups.setdefault((str(span["trace_id"]), str(key)), []).append(span)
    duplicates: list[dict[str, Any]] = []
    for (trace_id, key), group in sorted(groups.items()):
        if len(group) < 2:
            continue
        dedup_hits = [bool((span.get("attrs") or {}).get("dedup_hit")) for span in group]
        if any(dedup_hits):
            continue  # 有去重命中 → 重复调用是幂等的，不算重复副作用
        duplicates.append(
            {
                "trace_id": trace_id,
                "idempotency_key": key,
                "spans": [span["span_id"] for span in group],
                "dedup_hit": dedup_hits,
            }
        )
    return duplicates


def _dsh_write_call_ids(spans: Iterable[Mapping[str, Any]]) -> tuple[set[str], set[str]]:
    """DSH 侧 tool span 的 `callId`，按工具名映射拆成 (write, readonly)。

    只读工具不产 journal，本来就不会有 join 行，不能算 unmapped。
    工具名 → 网关名的映射表在 `obs/ingest.py`（§13），这里复用同一张表，不另造一份。
    """
    write_ids: set[str] = set()
    readonly_ids: set[str] = set()
    for span in spans:
        attrs = span.get("attrs") or {}
        if span["kind"] != "tool" or not attrs.get("dsh_side"):
            continue
        call_id = attrs.get("call_id")
        if not call_id:
            continue
        mapped = map_tool(attrs.get("tool_name_mapped") or span.get("name"))
        if mapped is None:
            continue
        if mapped[1] == "write":
            write_ids.add(str(call_id))
        else:
            readonly_ids.add(str(call_id))
    return write_ids, readonly_ids


def _join_metrics(
    links: Iterable[Mapping[str, Any]], spans: Iterable[Mapping[str, Any]]
) -> dict[str, Any]:
    """join 指标的分子/分母（口径见 README §13，**只在这里算一次**）。"""
    rows = list(links)
    exact = [row for row in rows if row.get("join_kind") == "exact"]
    heuristic = [row for row in rows if row.get("join_kind") == "heuristic"]
    unmatched = [row for row in rows if row.get("join_kind") == "unmatched"]
    readonly = [row for row in rows if row.get("join_kind") == "readonly"]
    not_dsh = [row for row in rows if row.get("join_kind") == "not_dsh_origin"]
    # 分母只数 DSH 侧的写调用：网关侧孤儿（evidence.source=="journal" / no_dsh_event）
    # 没有对应的 DSH 调用可 join，不占分母，但仍然落行、仍然算 gap。
    dsh_unmatched = [
        row
        for row in unmatched
        if (row.get("evidence") or {}).get("source") != "journal"
    ]
    journal_only = len(unmatched) - len(dsh_unmatched)
    denominator = len(exact) + len(heuristic) + len(dsh_unmatched)

    write_ids, readonly_ids = _dsh_write_call_ids(spans)
    mapped_ids = {
        str(row["dsh_call_id"])
        for row in (exact + heuristic)
        if row.get("dsh_call_id")
    }
    unmapped = sorted(write_ids - mapped_ids)

    by_join_kind: dict[str, int] = {}
    by_join_method: dict[str, int] = {}
    for row in rows:
        kind = str(row.get("join_kind") or "unmatched")
        by_join_kind[kind] = by_join_kind.get(kind, 0) + 1
        method = str(row.get("join_method") or "none")
        by_join_method[method] = by_join_method.get(method, 0) + 1

    return {
        "links": len(rows),
        "exact": len(exact),
        "heuristic": len(heuristic),
        "unmatched": len(unmatched),
        "readonly": len(readonly),
        "not_dsh_origin": len(not_dsh),
        "journal_only_unmatched": journal_only,
        "denominator": denominator,
        "exact_ratio": round(len(exact) / denominator, 4) if denominator else None,
        "heuristic_ratio": round(len(heuristic) / denominator, 4) if denominator else None,
        "dsh_write_calls": len(write_ids),
        "dsh_readonly_calls": len(readonly_ids),
        "unmapped": unmapped,
        "by_join_kind": dict(sorted(by_join_kind.items())),
        "by_join_method": dict(sorted(by_join_method.items())),
        "gaps": [
            {
                "join_kind": row.get("join_kind"),
                "reason": (row.get("evidence") or {}).get("reason"),
                "tool": (row.get("evidence") or {}).get("tool"),
                "gateway_call_id": row.get("gateway_call_id"),
                "dsh_call_id": row.get("dsh_call_id"),
                "trace_id": row.get("trace_id"),
            }
            for row in unmatched
        ],
    }


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="D1 观测验收断言")
    parser.add_argument("--db", default="obs/obs.db", help="SQLite 路径（默认 obs/obs.db）")
    parser.add_argument("--assert", dest="do_assert", action="store_true", help="执行断言")
    parser.add_argument("--min-spans", type=int, default=200)
    parser.add_argument("--min-traces", type=int, default=3)
    parser.add_argument("--json", dest="as_json", action="store_true", help="输出 JSON")
    parser.add_argument(
        "--require-links",
        action="store_true",
        help=(
            "join 三项改硬断言：分母>0、exact_ratio==1.0、heuristic_ratio<=0.05、"
            "unmapped_dsh_call_id==0（否则 FAIL；不加时分母 0 记 SKIP）"
        ),
    )
    parser.add_argument("--chain-audit", default="", help="控制链单链 JSONL（verify_chain）")
    parser.add_argument("--chain-review", default="", help="人审链单链 JSONL（verify_chain）")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    db_path = Path(args.db)
    if not db_path.is_file():
        print(f"[check_obs] ERROR: db not found: {db_path}", file=sys.stderr)
        return 2
    store = ObsStore(db_path)
    try:
        counts = store.counts()
        spans = store.spans()
        links = store.links()
    finally:
        store.close()

    results: list[dict[str, Any]] = []
    results.append(
        _result(
            PASS if counts["spans"] >= args.min_spans else FAIL,
            "spans",
            counts["spans"],
            f">= {args.min_spans}",
            "",
        )
    )
    results.append(
        _result(
            PASS if counts["traces"] >= args.min_traces else FAIL,
            "traces",
            counts["traces"],
            f">= {args.min_traces}",
            "",
        )
    )
    for kind in KINDS:
        actual = counts["kinds"].get(kind, 0)
        results.append(
            _result(
                PASS if actual >= 1 else FAIL,
                f"kind[{kind}]",
                actual,
                ">= 1",
                "",
            )
        )

    # join 指标（分母 0 → SKIP；`--require-links` 时改判 FAIL）
    join = _join_metrics(links, spans)
    if join["denominator"]:
        exact_status = PASS if join["exact"] == join["denominator"] else FAIL
        heuristic_status = PASS if (join["heuristic_ratio"] or 0.0) <= 0.05 else FAIL
        exact_actual: Any = join["exact_ratio"]
        heuristic_actual: Any = join["heuristic_ratio"]
    else:
        exact_status = FAIL if args.require_links else SKIP
        heuristic_status = exact_status
        exact_actual = "n/a"
        heuristic_actual = "n/a"
    results.append(
        _result(
            exact_status,
            "write_tool_exact_join_ratio",
            exact_actual,
            "== 1.0",
            "{exact}/{den} 写调用（排除 readonly {ro} / not_dsh_origin {ndo}）".format(
                exact=join["exact"],
                den=join["denominator"],
                ro=join["readonly"],
                ndo=join["not_dsh_origin"],
            ),
        )
    )
    results.append(
        _result(
            heuristic_status,
            "heuristic_join_ratio",
            heuristic_actual,
            "<= 0.05",
            "{heuristic}/{den} 写调用（分母同上）".format(
                heuristic=join["heuristic"], den=join["denominator"]
            ),
        )
    )

    if not join["dsh_write_calls"]:
        unmapped_status = FAIL if args.require_links else SKIP
        unmapped_actual: Any = "n/a"
        unmapped_evidence = "无 DSH 写工具调用（readonly {ro} 个不参与）".format(
            ro=join["dsh_readonly_calls"]
        )
    else:
        unmapped_status = PASS if not join["unmapped"] else FAIL
        unmapped_actual = len(join["unmapped"])
        unmapped_evidence = "DSH 写调用 {n} 个；unmapped={ids}".format(
            n=join["dsh_write_calls"], ids=join["unmapped"][:5]
        )
    results.append(
        _result(
            unmapped_status,
            "unmapped_dsh_call_id",
            unmapped_actual,
            "== 0",
            unmapped_evidence,
        )
    )

    # 便于 grep 的三行前缀别名（值与上面三项相同）
    for alias, source, actual, threshold in (
        ("join_exact_ratio", "write_tool_exact_join_ratio", exact_actual, "== 1.0"),
        ("join_heuristic_ratio", "heuristic_join_ratio", heuristic_actual, "<= 0.05"),
        ("join_unmapped", "unmapped_dsh_call_id", unmapped_actual, "== 0"),
    ):
        status = {
            "write_tool_exact_join_ratio": exact_status,
            "heuristic_join_ratio": heuristic_status,
            "unmapped_dsh_call_id": unmapped_status,
        }[source]
        results.append(_result(status, alias, actual, threshold, f"alias of {source}"))

    invalid = _durations(spans)
    results.append(
        _result(
            PASS if not invalid else FAIL,
            "invalid_duration_count",
            len(invalid),
            "== 0",
            f"span_ids={[span['span_id'] for span in invalid][:5]}",
        )
    )

    duplicates = _duplicate_side_effects(spans)
    results.append(
        _result(
            PASS if not duplicates else FAIL,
            "duplicate_side_effects",
            len(duplicates),
            "== 0",
            f"keys={[item['idempotency_key'] for item in duplicates][:5]}",
        )
    )

    chain_rows = check_chains(
        db_path.parent, args.chain_audit, args.chain_review, db_path
    )
    results.extend(chain_rows)

    failures = [row for row in results if row["status"] == FAIL]
    skips = [row for row in results if row["status"] == SKIP]

    if args.as_json:
        payload = {
            "db": str(db_path),
            "counts": counts,
            "results": results,
            "failures": len(failures),
            "skips": len(skips),
            "ok": not failures,
            "join": join,
            "provenance": _provenance(db_path.parent, db_path),
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(f"# check_obs db={db_path}")
        print(
            f"# spans={counts['spans']} traces={counts['traces']} links={counts['links']} "
            f"metrics={counts['metrics']} events={counts['events']}"
        )
        print(
            "# links by_join_kind={kind} by_join_method={method}".format(
                kind=join["by_join_kind"], method=join["by_join_method"]
            )
        )
        print("")
        for row in results:
            _print_row(row)
        print("")
        if join["gaps"]:
            print("# join gaps（未匹配的写调用，逐条可见）")
            for gap in join["gaps"]:
                print(
                    "#   reason={reason} tool={tool} gw={gw} dsh={dsh} trace={trace}".format(
                        reason=gap["reason"],
                        tool=gap["tool"],
                        gw=gap["gateway_call_id"],
                        dsh=gap["dsh_call_id"],
                        trace=gap["trace_id"],
                    )
                )
            print("")
        print("")
        provenance = _provenance(db_path.parent, db_path)
        if provenance:
            print("# 来源（每类 span 来自哪个 run）")
            for item in provenance:
                kinds = {kind: value for kind, value in item["kinds_in_run"].items() if value}
                print(
                    f"#   {item['run_id']} ns={item['namespace'] or '-'} "
                    f"spans={item['spans']} {kinds}"
                )
            print("")
        print(
            "# 结论：{}（FAIL {} / SKIP {}）".format(
                "PASS" if not failures else "FAIL", len(failures), len(skips)
            )
        )
    return 0 if not failures else 1


def _provenance(db_dir: Path, db_path: Path | None = None) -> list[dict[str, Any]]:
    reports_dir = db_dir / "ingest-reports"
    if not reports_dir.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for report_path in sorted(reports_dir.glob("*.json")):
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not _report_matches_db(report, db_path):
            continue
        kinds = report.get("kinds_in_run") or {}
        items.append(
            {
                "run_id": report.get("run_id"),
                "namespace": report.get("namespace"),
                "spans": sum(int(value) for value in kinds.values()) or report.get("spans_added", 0),
                "kinds_in_run": kinds,
                "report": str(report_path),
            }
        )
    return items


if __name__ == "__main__":
    raise SystemExit(main())
