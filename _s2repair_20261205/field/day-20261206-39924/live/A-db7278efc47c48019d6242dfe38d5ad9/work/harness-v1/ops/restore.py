#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""P1-03 ① 恢复演练：从备份重建到**临时目录**，逐项断言并记录 RTO。

硬约束
------
**只往 `--target` 写，永不覆盖生产。** `_assert_safe_target()` 在删/写之前先校验：

- `--target` 必须在 `_wp11_ops/` 下，或在系统临时目录下；
- `--target` 不能是 `ROOT` 自身、不能是 `ROOT` 的祖先；
- `--target` 不能落在任何被备份的生产目录里（`obs/`、`runs/`、`policy/`、`controlplane/`）。

任何一条不满足 → 退出码 2，一个字节都不动。

四条断言（少一条就不算"恢复成功"）
----------------------------------
1. **逐文件 sha256 == manifest**：备份搬运过程中没坏，恢复也没坏；
2. **SQLite 可打开且 `quick_check=ok`**：库是完整的，不是撕裂页；
3. **逐表行数 == manifest**：库完整但"少了一半数据"是最阴的失败，必须比行数；
4. **审计链 `verify_chain()` == True**：链能自证没断（复用 `obs/alerts.py` 的只读取链函数）。

RTO 口径
--------
- `rto_s` = 实际恢复耗时（建目录 + 拷文件 + 打开 SQLite 落盘），**不含断言**；
  这是"灾难发生后多久能拿回数据"的诚实数字。
- `verify_s` = 断言耗时（含两次全量 sha256 与链校验）。
- `total_s` = 两者之和。

用法
----
    python ops/restore.py --backup _wp11_ops/backups/bk-20261130T231500-daily --delete-target
    python ops/restore.py --backup <dir> --target _wp11_ops/drill/restore-manual
    python ops/restore.py --backup <dir> --report _wp11_ops/evidence/restore-drill.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping

ROOT = Path(__file__).resolve().parents[1]
for _path in (ROOT, ROOT / "src"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

DRILL_ROOT = ROOT / "_wp11_ops" / "drill"
PASS, FAIL, SKIP, WARN = "PASS", "FAIL", "SKIP", "WARN"

#: 生产目录相对 ROOT 的前缀：恢复目标**禁止**落在这里
PROD_PREFIXES: tuple[str, ...] = (
    "obs", "runs", "policy", "controlplane", "api", "review", "src", "supply",
    "eval", "deploy", "tests", "obs/evidence", "controlplane/state",
)


class RestoreError(RuntimeError):
    """目标路径不安全 / 备份不可用。"""


def _now() -> datetime:
    return datetime.now().astimezone()


def _sha256(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def _row(status: str, name: str, actual: Any, expected: Any, evidence: str = "") -> dict[str, Any]:
    return {"status": status, "name": name, "actual": actual, "expected": expected,
            "evidence": evidence}


def _is_under(path: Path, base: Path) -> bool:
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except ValueError:
        return False


def _assert_safe_target(target: Path, root: Path = ROOT) -> Path:
    """拒绝任何可能踩到生产数据的目标路径。返回 resolve 后的路径。"""
    resolved = target.resolve()
    allowed_roots = [(root / "_wp11_ops").resolve(), Path(tempfile.gettempdir()).resolve()]
    if not any(_is_under(resolved, base) for base in allowed_roots):
        raise RestoreError(
            f"恢复目标必须在 {allowed_roots[0]} 或系统临时目录下，拒绝 {resolved}"
        )
    if resolved == root.resolve() or _is_under(root.resolve(), resolved):
        raise RestoreError(f"恢复目标不能是仓库根或其祖先：{resolved}")
    for prefix in PROD_PREFIXES:
        prod = (root / prefix).resolve()
        if resolved == prod or _is_under(resolved, prod):
            raise RestoreError(f"恢复目标落在生产目录 {prefix}/ 内，拒绝：{resolved}")
    return resolved


def _table_counts(db: Path) -> dict[str, int]:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        tables = [
            row[0]
            for row in con.execute(
                "select name from sqlite_master where type='table' "
                "and name not like 'sqlite_%' order by name"
            )
        ]
        return {name: int(con.execute(f'select count(*) from "{name}"').fetchone()[0])
                for name in tables}
    finally:
        con.close()


def _quick_check(db: Path) -> str:
    con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
    try:
        return str(con.execute("pragma quick_check").fetchone()[0])
    finally:
        con.close()


def _verify_chain(path: Path, chain: str) -> tuple[bool, int | None, str]:
    """复用 `obs/alerts.py` 的只读取链函数（不构造实例、不写盘）。"""
    try:
        from obs.alerts import _verify_control, _verify_review  # noqa: PLC2701 - 只读取链复用
    except Exception as exc:  # noqa: BLE001 - 复用失败要看得见，不能当成通过
        return False, None, f"import obs.alerts failed: {type(exc).__name__}: {exc}"
    try:
        ok, broken = (_verify_review(path) if chain == "review" else _verify_control(path))
        return bool(ok), broken, ""
    except Exception as exc:  # noqa: BLE001
        return False, None, f"{type(exc).__name__}: {exc}"


def restore(
    *,
    backup_dir: Path,
    target: Path,
    root: Path = ROOT,
    delete_target: bool = False,
    verify_chains: bool = True,
) -> dict[str, Any]:
    """把备份恢复到 `target` 并返回报告（不抛断言失败，失败写进 rows）。"""
    started_all = time.perf_counter()
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.is_file():
        raise RestoreError(f"manifest 不存在：{manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if int(manifest.get("schema", 0)) != 1:
        raise RestoreError(f"未知 manifest schema：{manifest.get('schema')}")

    resolved = _assert_safe_target(target, root)
    deleted = False
    if resolved.exists():
        if not delete_target:
            raise RestoreError(
                f"目标已存在：{resolved}；要重建请加 --delete-target（只允许在演练目录内）"
            )
        shutil.rmtree(resolved)
        deleted = True
    resolved.mkdir(parents=True, exist_ok=True)

    items = list(manifest.get("items") or [])
    rows: list[dict[str, Any]] = []
    mapping: list[dict[str, str]] = []

    # ---------------- 阶段 1：拷贝（计入 RTO） ----------------
    t_copy = time.perf_counter()
    restored: list[dict[str, Any]] = []
    for item in items:
        if item.get("kind") == "inventory":
            rows.append(_row(SKIP, f"inventory[{item['source_rel']}]", "fingerprint-only",
                             "非文件备份", "索引说明只登记指纹，无实体可恢复"))
            continue
        src = backup_dir / item["target"]
        if not src.is_file():
            rows.append(_row(FAIL, f"present[{item['source_rel']}]", "missing", "exists",
                             str(src)))
            continue
        dst = resolved / item["target"].removeprefix("files/")
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
        mapping.append({"restored": str(dst), "original": item["source"]})
        restored.append({**item, "_restored": dst})
    rto_s = time.perf_counter() - t_copy

    # ---------------- 阶段 2：断言 ----------------
    t_verify = time.perf_counter()
    for item in restored:
        dst: Path = item["_restored"]
        expect = item.get("sha256")
        actual_sha = _sha256(dst)
        rows.append(
            _row(PASS if actual_sha == expect else FAIL, f"sha256[{item['source_rel']}]",
                 actual_sha[:16], (expect or "")[:16], str(dst))
        )
        if item.get("kind") != "sqlite":
            continue
        try:
            check = _quick_check(dst)
        except sqlite3.Error as exc:
            rows.append(_row(FAIL, f"quick_check[{item['source_rel']}]",
                             f"{type(exc).__name__}", "ok", str(dst)))
            continue
        rows.append(_row(PASS if check == "ok" else FAIL, f"quick_check[{item['source_rel']}]",
                         check, "ok", str(dst)))
        try:
            counts = _table_counts(dst)
        except sqlite3.Error as exc:
            rows.append(_row(FAIL, f"rows[{item['source_rel']}]",
                             f"{type(exc).__name__}", "openable", str(dst)))
            continue
        want: Mapping[str, int] = item.get("rows") or {}
        same = dict(counts) == dict(want)
        diff = {k: [want.get(k), counts.get(k)] for k in set(want) | set(counts)
                if want.get(k) != counts.get(k)}
        rows.append(
            _row(PASS if same else FAIL, f"rows[{item['source_rel']}]",
                 sum(counts.values()), sum(want.values()) if want else 0,
                 f"tables={len(counts)} diff={diff or '—'}")
        )
        # 表集合也必须一致：行数相同但表没了同样是恢复失败
        rows.append(
            _row(PASS if sorted(counts) == sorted(want) else FAIL,
                 f"tables[{item['source_rel']}]", sorted(counts), sorted(want), str(dst))
        )

    if verify_chains:
        for item in restored:
            chain = item.get("chain")
            if chain not in {"control", "review"}:
                continue
            dst = item["_restored"]
            ok, broken, err = _verify_chain(dst, chain)
            rows.append(
                _row(PASS if ok else FAIL, f"verify_chain[{chain}]", ok, True,
                     f"{dst} first_broken_seq={broken} {err}".strip())
            )
        if not any(item.get("chain") in {"control", "review"} for item in restored):
            rows.append(_row(SKIP, "verify_chain", "no chain items", "链可判",
                             "备份里没有带 chain 标记的文件"))
    verify_s = time.perf_counter() - t_verify
    total_s = time.perf_counter() - started_all

    failures = [r for r in rows if r["status"] == FAIL]
    report = {
        "schema": 1,
        "tool": "ops/restore.py",
        "checked_at": _now().isoformat(timespec="seconds"),
        "backup_id": manifest.get("backup_id"),
        "backup_dir": str(backup_dir).replace("\\", "/"),
        "target": str(resolved).replace("\\", "/"),
        "target_deleted_before_restore": deleted,
        "items_in_manifest": len(items),
        "items_restored": len(restored),
        "ok": not failures,
        "rto_s": round(rto_s, 3),
        "verify_s": round(verify_s, 3),
        "total_s": round(total_s, 3),
        "rows": rows,
        "failures": len(failures),
        "skips": sum(1 for r in rows if r["status"] == SKIP),
        "chain_ok": {
            r["name"]: r["status"] for r in rows if r["name"].startswith("verify_chain")
        },
        "row_counts": {
            item["source_rel"]: {"restored": _safe_counts(item["_restored"]),
                                 "manifest": item.get("rows")}
            for item in restored if item.get("kind") == "sqlite"
        },
        "restore_map": mapping,
        "manifest_totals": manifest.get("totals"),
    }
    return report


def _safe_counts(db: Path) -> dict[str, int] | None:
    try:
        return _table_counts(db)
    except sqlite3.Error:
        return None


def render_md(report: Mapping[str, Any]) -> str:
    verdict = "PASS" if report["ok"] else "FAIL"
    lines = [
        "# 恢复演练报告（P1-03 ①）",
        "",
        f"- **结论：{verdict}**　失败 {report['failures']} 项 / SKIP {report['skips']} 项",
        f"- 备份：`{report['backup_id']}`　来源 `{report['backup_dir']}`",
        f"- 恢复目标：`{report['target']}`（恢复前删除：{report['target_deleted_before_restore']}）",
        f"- **RTO（拷贝+建库，不含断言）：{report['rto_s']} s**　"
        f"断言耗时 {report['verify_s']} s　合计 {report['total_s']} s",
        f"- 恢复文件：{report['items_restored']}/{report['items_in_manifest']}",
        f"- 审计链：{' / '.join(f'{k}={v}' for k, v in report['chain_ok'].items()) or '—'}",
        "",
        "## 逐表行数（恢复 vs manifest）",
        "",
        "| DB（源相对路径） | 表 | 恢复 | manifest |",
        "|---|---|---|---|",
    ]
    for source, pair in report["row_counts"].items():
        got = pair.get("restored") or {}
        want = pair.get("manifest") or {}
        for table in sorted(set(got) | set(want)):
            lines.append(f"| `{source}` | `{table}` | {got.get(table, '—')} | {want.get(table, '—')} |")
    lines += ["", "## 断言明细", "", "| 结论 | 断言 | 实际 | 期望 | 证据 |", "|---|---|---|---|---|"]
    for row in report["rows"]:
        lines.append(
            f"| {row['status']} | `{row['name']}` | {_short(row['actual'])} | "
            f"{_short(row['expected'])} | {_short(row['evidence'])} |"
        )
    lines += ["", "> `verify_chain` 口径：复用 `obs/alerts.py` 的只读取链函数，"
                  "对备份里的 `audit.jsonl` / `review_audit.jsonl` 单链文件重新验链，"
                  "不写回任何文件。", ""]
    return "\n".join(lines)


def _short(value: Any, limit: int = 90) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = text.replace("|", "\\|").replace("\n", " ")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="P1-03 恢复演练（只恢复／核对，不覆盖生产）")
    ap.add_argument("--backup", required=True, help="备份目录（含 manifest.json）")
    ap.add_argument("--target", default="", help="恢复目标目录（默认 _wp11_ops/drill/restore-<ts>）")
    ap.add_argument("--delete-target", action="store_true", help="目标已存在时先删除再恢复")
    ap.add_argument("--no-chain", action="store_true", help="跳过 verify_chain 断言")
    ap.add_argument("--report", default="", help="报告 JSON 落盘路径")
    ap.add_argument("--md", default="", help="报告 Markdown 落盘路径")
    ap.add_argument("--quiet", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    backup_dir = Path(args.backup)
    if not backup_dir.is_absolute():
        backup_dir = (Path.cwd() / backup_dir)
    target = Path(args.target) if args.target else DRILL_ROOT / (
        "restore-" + _now().strftime("%Y%m%dT%H%M%S")
    )
    try:
        report = restore(
            backup_dir=backup_dir,
            target=target,
            delete_target=args.delete_target,
            verify_chains=not args.no_chain,
        )
    except (RestoreError, OSError, sqlite3.Error) as exc:
        print(f"[restore] FAIL: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.report:
        out = Path(args.report)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                       encoding="utf-8")
    if args.md:
        out = Path(args.md)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_md(report), encoding="utf-8", newline="\n")

    if not args.quiet:
        print(f"# restore drill  backup={report['backup_id']}")
        print(f"# target={report['target']}  deleted_before={report['target_deleted_before_restore']}")
        for row in report["rows"]:
            print(f"{row['status']:4s}  {row['name']:44s}  actual={_short(row['actual'], 34):<34}  "
                  f"expected={_short(row['expected'], 22):<22}  {_short(row['evidence'], 60)}")
        print("")
        print(f"# RTO={report['rto_s']}s  verify={report['verify_s']}s  total={report['total_s']}s")
        print(f"# 结论：{'PASS' if report['ok'] else 'FAIL'}"
              f"（FAIL {report['failures']} / SKIP {report['skips']}）")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
