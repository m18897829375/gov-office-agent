# -*- coding: utf-8 -*-
"""P1-03 运维件（`ops/`）的回归测试：备份 / 恢复 / 告警 / 卫生 / 容量 / 门禁。

这些测试**不碰生产路径**：备份与恢复都在 `tmp_path` 里造小树，
容量核对与策略编译门禁只读仓库文件，S3 回归只读既有产物。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

import ops.alerts_check as alerts
import ops.backup as backup
import ops.check_capacity as capacity
import ops.disk_hygiene as hygiene
import ops.restore as restore
import ops.upgrade_gate as gate

ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 夹具：一棵最小的"生产树"（一个 SQLite + 一个链文件 + 一个配置）
# ---------------------------------------------------------------------------


def _make_tree(base: Path) -> Path:
    (base / "obs").mkdir(parents=True)
    (base / "runs" / "web-v1").mkdir(parents=True)
    (base / "policy").mkdir(parents=True)

    con = sqlite3.connect(base / "obs" / "obs.db")
    con.execute("create table obs_spans(span_id text primary key, kind text)")
    con.executemany("insert into obs_spans values (?,?)",
                    [(f"s{i}", "tool") for i in range(7)])
    con.commit()
    con.close()

    state = sqlite3.connect(base / "runs" / "web-v1" / "state.db")
    state.execute("create table tasks(id text primary key)")
    state.executemany("insert into tasks values (?)", [("t1",), ("t2",), ("t3",)])
    state.commit()
    state.close()

    (base / "runs" / "web-v1" / "journal.ndjson").write_text('{"a":1}\n{"a":2}\n',
                                                             encoding="utf-8")
    (base / "policy" / "policy.yaml").write_text("version: 1\nname: t\n", encoding="utf-8")
    return base


TREE_SPECS = (
    backup.FileSpec("db", "obs/obs.db", "db/obs/obs.db", "sqlite"),
    backup.FileSpec("state", "runs/web-v1/state.db", "state/runs/web-v1/state.db", "sqlite"),
    backup.FileSpec("chain", "runs/web-v1/journal.ndjson", "chain/journal.ndjson"),
    backup.FileSpec("config", "policy/policy.yaml", "config/policy.yaml"),
)


@pytest.fixture()
def small_tree(tmp_path: Path, monkeypatch) -> Path:
    base = tmp_path / "tree"
    _make_tree(base)
    monkeypatch.setattr(backup, "SPECS", TREE_SPECS)
    monkeypatch.setattr(backup, "INDEX_ROOTS", ())
    return base


def _do_backup(base: Path, dest: Path, **kwargs) -> dict:
    return backup.run_backup(root=base, dest=dest, include_profile=False,
                             include_index=False, prune=False, **kwargs)


# ---------------------------------------------------------------------------
# ① 备份
# ---------------------------------------------------------------------------


def test_backup_manifest_hashes_rows_and_sums(small_tree: Path, tmp_path: Path) -> None:
    manifest = _do_backup(small_tree, tmp_path / "backups", tier="daily", tag="t1")
    assert manifest["ok"], manifest["missing_required"]
    assert manifest["totals"]["items"] == len(TREE_SPECS)
    assert manifest["tier"] == "daily" and manifest["keep_days"] == 7
    bdir = Path(manifest["backup_dir"])
    assert (bdir / "manifest.json").is_file()
    assert (bdir / "SHA256SUMS").is_file()
    assert (bdir / "RESTORE.md").is_file()

    on_disk = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
    assert on_disk["totals"] == manifest["totals"]

    sums = (bdir / "SHA256SUMS").read_text(encoding="utf-8").splitlines()
    assert len(sums) == len(TREE_SPECS)
    for line in sums:
        digest, rel = line.split("  ", 1)
        assert backup._sha256(bdir / rel) == digest

    by_source = {item["source_rel"]: item for item in manifest["items"]}
    assert by_source["obs/obs.db"]["rows"] == {"obs_spans": 7}
    assert by_source["runs/web-v1/state.db"]["rows"] == {"tasks": 3}
    assert by_source["obs/obs.db"]["quick_check"] == "ok"
    # 备份出的库必须是单文件（不带 -wal 尾巴），否则 sha256 断言会随 checkpoint 抖动
    assert not (bdir / "files" / "db" / "obs" / "obs.db-wal").exists()


def test_backup_reports_missing_required(small_tree: Path, tmp_path: Path,
                                         monkeypatch) -> None:
    specs = TREE_SPECS + (
        backup.FileSpec("db", "obs/nope.db", "db/obs/nope.db", "sqlite"),
    )
    monkeypatch.setattr(backup, "SPECS", specs)
    manifest = _do_backup(small_tree, tmp_path / "backups")
    assert not manifest["ok"]
    assert manifest["missing_required"] == ["obs/nope.db"]
    assert any(item["source"] == "obs/nope.db" for item in manifest["skipped"])


def test_backup_monthly_tier_retention() -> None:
    assert backup.TIER_KEEP_DAYS == {"daily": 7, "monthly": 30}


def test_prune_removes_only_expired_same_tier(tmp_path: Path) -> None:
    dest = tmp_path / "backups"
    old_daily = dest / "bk-20200101T000000-daily"
    old_monthly = dest / "bk-20200101T000000-monthly"
    fresh_daily = dest / (datetime.now().strftime("bk-%Y%m%dT%H%M%S") + "-daily")
    for path in (old_daily, old_monthly, fresh_daily):
        path.mkdir(parents=True)
        (path / "x.txt").write_text("x", encoding="utf-8")

    dry = backup.prune_old(dest=dest, tier="daily", keep_days=7, dry_run=True)
    assert [r["backup_id"] for r in dry["removed"]] == [old_daily.name]
    assert old_daily.is_dir()  # dry-run 不能删

    real = backup.prune_old(dest=dest, tier="daily", keep_days=7, dry_run=False)
    assert [r["backup_id"] for r in real["removed"]] == [old_daily.name]
    assert not old_daily.exists()
    assert old_monthly.is_dir() and fresh_daily.is_dir()


def test_redact_removes_secret_values() -> None:
    text = "api_key: sk-abcdefghijklmnop\nplain: 1\nmodel: moe-a3b\n"
    out, changed = backup.redact(text)
    assert changed
    assert "sk-abcdefghijklmnop" not in out
    assert "model: moe-a3b" in out


# ---------------------------------------------------------------------------
# ① 恢复演练
# ---------------------------------------------------------------------------


def test_restore_roundtrip_matches_row_counts(small_tree: Path, tmp_path: Path) -> None:
    manifest = _do_backup(small_tree, tmp_path / "backups")
    target = tmp_path / "drill" / "restore"
    report = restore.restore(backup_dir=Path(manifest["backup_dir"]), target=target,
                            root=tmp_path, delete_target=True)
    assert report["ok"], [r for r in report["rows"] if r["status"] == "FAIL"]
    assert report["items_restored"] == len(TREE_SPECS)
    assert report["rto_s"] > 0 and report["total_s"] >= report["rto_s"]
    assert report["row_counts"]["obs/obs.db"]["restored"] == {"obs_spans": 7}
    assert report["row_counts"]["runs/web-v1/state.db"]["restored"] == {"tasks": 3}
    assert (target / "db" / "obs" / "obs.db").is_file()
    assert (target / "config" / "policy.yaml").is_file()
    # 恢复映射能指回原始路径
    mapping = {m["original"] for m in report["restore_map"]}
    assert any(m.endswith("obs/obs.db") or m.endswith("obs\\obs.db") for m in mapping)


def test_restore_detects_tampered_backup(small_tree: Path, tmp_path: Path) -> None:
    manifest = _do_backup(small_tree, tmp_path / "backups")
    bdir = Path(manifest["backup_dir"])
    victim = bdir / "files" / "config" / "policy.yaml"
    victim.write_text("version: 9\n", encoding="utf-8")

    report = restore.restore(backup_dir=bdir, target=tmp_path / "drill" / "tampered",
                            root=tmp_path, delete_target=True)
    assert not report["ok"]
    failed = [r["name"] for r in report["rows"] if r["status"] == "FAIL"]
    assert any(name.startswith("sha256[") for name in failed)


def test_restore_refuses_production_target(tmp_path: Path) -> None:
    with pytest.raises(restore.RestoreError):
        restore._assert_safe_target(ROOT / "obs" / "restore-should-not-happen", ROOT)
    # 演练目录是允许的
    ok = restore._assert_safe_target(ROOT / "_wp11_ops" / "drill" / "unit", ROOT)
    assert ok.name == "unit"


def test_restore_refuses_existing_target_without_flag(small_tree: Path,
                                                      tmp_path: Path) -> None:
    manifest = _do_backup(small_tree, tmp_path / "backups")
    target = tmp_path / "drill" / "occupied"
    target.mkdir(parents=True)
    (target / "keep.txt").write_text("x", encoding="utf-8")
    with pytest.raises(restore.RestoreError):
        restore.restore(backup_dir=Path(manifest["backup_dir"]), target=target,
                        root=tmp_path, delete_target=False)
    assert (target / "keep.txt").is_file()  # 一个字节都不该动


def test_restore_verified_chain_flag_when_no_chain(tmp_path: Path, small_tree: Path) -> None:
    """备份里没有带 chain 标记的文件时，verify_chain 必须是 SKIP 而不是 PASS。"""
    manifest = _do_backup(small_tree, tmp_path / "backups")
    report = restore.restore(backup_dir=Path(manifest["backup_dir"]),
                            target=tmp_path / "drill" / "nochain", root=tmp_path,
                            delete_target=True, verify_chains=True)
    rows = {r["name"]: r["status"] for r in report["rows"]}
    assert rows["verify_chain"] == "SKIP"


# ---------------------------------------------------------------------------
# ③ 告警
# ---------------------------------------------------------------------------


def test_dry_run_lands_records_and_dedups(tmp_path: Path) -> None:
    sink = tmp_path / "alerts.jsonl"
    report = alerts.run_dry_run(sink_path=sink, dedup_window_s=300.0)
    assert report["ok"], [r for r in report["rows"] if r["status"] == "FAIL"]
    assert report["synthetic_events"] == 7
    records = [json.loads(line) for line in sink.read_text("utf-8").splitlines() if line]
    assert len(records) == report["records"]
    assert any(r["suppressed"] for r in records)
    assert any(r["occurrences"] == 2 for r in records)
    assert all(r["dry_run"] is True for r in records)


def test_sink_window_expiry_retriggers(tmp_path: Path) -> None:
    sink = tmp_path / "a.jsonl"
    moment = datetime(2026, 11, 30, 23, 0, 0)
    first = alerts.FileSink(sink, dedup_window_s=60, now=moment)
    alert = alerts.fake_events()[0]
    r1 = first.emit(alert, dry_run=True)
    assert r1["suppressed"] is False and r1["occurrences"] == 1

    same_window = alerts.FileSink(sink, dedup_window_s=60, now=moment + timedelta(seconds=30))
    r2 = same_window.emit(alert, dry_run=True)
    assert r2["suppressed"] is True and r2["occurrences"] == 2

    later = alerts.FileSink(sink, dedup_window_s=60, now=moment + timedelta(seconds=120))
    r3 = later.emit(alert, dry_run=True)
    assert r3["suppressed"] is False and r3["occurrences"] == 1


def test_dedup_detail_separates_chain_failures() -> None:
    control = {"name": "verify_chain", "value": 1, "threshold": "0 broken",
               "evidence": {"failed_chains": ["control"]}}
    review = {"name": "verify_chain", "value": 1, "threshold": "0 broken",
              "evidence": {"failed_chains": ["review"]}}
    assert alerts.dedup_key(control) != alerts.dedup_key(review)
    assert alerts.dedup_key(control) == alerts.dedup_key(
        {"name": "verify_chain", "value": 1, "threshold": "0 broken",
         "evidence": {"failed_chains": ["control"], "extra": "volatile"}}
    )


def test_engine_alert_missing_field_is_skip() -> None:
    thresholds = {"waiting_sustained_seconds": 5, "preemption_growth_max": 0,
                  "kv_cache_high": 0.8, "ttft_p95_ms": 5000}
    samples = [{"ts": "2026-11-30T23:00:00+08:00", "waiting": 0, "running": 2}]
    by_name = {a["name"]: a for a in alerts.engine_alerts(samples, thresholds)}
    assert by_name["waiting_sustained"]["skipped"] is not True
    for name in ("preemption_growth", "kv_cache_saturation", "ttft_p95"):
        assert by_name[name]["skipped"] is True, name


def test_engine_alert_detects_saturation_and_waiting() -> None:
    thresholds = {"waiting_sustained_seconds": 5, "preemption_growth_max": 0,
                  "kv_cache_high": 0.8, "ttft_p95_ms": 5000}
    samples = [
        {"ts": "2026-11-30T23:00:00+08:00", "waiting": 3, "kv_cache_usage_perc": 0.95,
         "preemptions_total": 0, "ttft_p95_ms": 8100},
        {"ts": "2026-11-30T23:00:20+08:00", "waiting": 4, "kv_cache_usage_perc": 0.96,
         "preemptions_total": 5, "ttft_p95_ms": 9000},
    ]
    by_name = {a["name"]: a for a in alerts.engine_alerts(samples, thresholds)}
    assert by_name["waiting_sustained"]["ok"] is False
    assert by_name["waiting_sustained"]["value"] >= 20
    assert by_name["kv_cache_saturation"]["ok"] is False
    assert by_name["preemption_growth"]["ok"] is False
    assert by_name["ttft_p95"]["ok"] is False


def test_engine_alert_healthy_samples_pass() -> None:
    thresholds = {"waiting_sustained_seconds": 5, "preemption_growth_max": 0,
                  "kv_cache_high": 0.8, "ttft_p95_ms": 5000}
    samples = [
        {"ts": "2026-11-30T23:00:00+08:00", "waiting": 0, "kv_cache_usage_perc": 0.3,
         "preemptions_total": 2, "ttft_p95_ms": 1200},
        {"ts": "2026-11-30T23:00:10+08:00", "waiting": 0, "kv_cache_usage_perc": 0.35,
         "preemptions_total": 2, "ttft_p95_ms": 1500},
    ]
    assert all(a["ok"] for a in alerts.engine_alerts(samples, thresholds))


def test_parse_engine_metrics_accepts_jsonl(tmp_path: Path) -> None:
    path = tmp_path / "m.jsonl"
    path.write_text(
        '{"ts": "2026-11-30T23:00:00+08:00", "waiting": 1, "running": 2}\n'
        '{"ts": "2026-11-30T23:00:05+08:00", "waiting": 0, "running": 1}\n',
        encoding="utf-8")
    rows = alerts.parse_engine_metrics(path)
    assert len(rows) == 2 and rows[0]["waiting"] == 1


def test_parse_engine_metrics_accepts_prom_text(tmp_path: Path) -> None:
    path = tmp_path / "metrics.txt"
    path.write_text(
        "# HELP vllm:num_requests_waiting Waiting\n"
        "# TYPE vllm:num_requests_waiting gauge\n"
        "vllm:num_requests_waiting 2.0\n"
        "vllm:num_requests_running 14.0\n"
        "vllm:gpu_cache_usage_perc 0.55\n"
        "vllm:num_preemptions_total 1.0\n",
        encoding="utf-8")
    row = alerts.parse_engine_metrics(path)[0]
    assert row["waiting"] == 2.0 and row["kv_cache_usage_perc"] == 0.55
    assert row["ts_synthetic"] is True


def test_alert_skipped_translates_chain_skip() -> None:
    alert = {"name": "verify_chain", "ok": True, "evidence": {
        "chains": [{"chain": "control", "skipped": "no chain file"},
                   {"chain": "review", "skipped": "no chain file"}],
        "skipped_chains": ["control", "review"]}}
    assert alerts.alert_skipped(alert) is True

    partial = {"name": "verify_chain", "ok": True, "evidence": {
        "chains": [{"chain": "control", "ok": True},
                   {"chain": "review", "skipped": "no chain file"}]}}
    assert alerts.alert_skipped(partial) is False


# ---------------------------------------------------------------------------
# ④ 卫生
# ---------------------------------------------------------------------------


def test_protected_prefixes_are_excluded() -> None:
    assert hygiene._is_protected("obs/obs.db")
    assert hygiene._is_protected("_wp2_e193/demo-run/api.db")
    assert hygiene._is_protected("_envsetup-20261130/x.log")
    assert hygiene._is_protected("runs/e2e/x/README.md")
    assert hygiene._is_protected("runs/tmp/old.log") is None


def test_build_candidates_moves_protected_to_skips() -> None:
    runs = {"top_stale": [
        {"path": "runs/tmp/a.log", "bytes": 100, "age_days": 90},
        {"path": "obs/old.db", "bytes": 200, "age_days": 90},
    ]}
    logs = {"top_by_size": [], "over_threshold": []}
    candidates, skipped = hygiene.build_candidates(runs=runs, logs=logs, stale_days=30,
                                                   log_warn_mb=200)
    assert [c["path"] for c in candidates] == ["runs/tmp/a.log"]
    assert [s["path"] for s in skipped] == ["obs/old.db"]
    assert "protected-prefix" in skipped[0]["reason"]


def test_hygiene_thresholds_come_from_capacity_yaml() -> None:
    thresholds = hygiene.load_thresholds(ROOT / "ops" / "capacity.yaml")
    assert thresholds["source"] == "capacity.yaml"
    assert thresholds["stale_days"] == 30
    assert thresholds["log_warn_mb"] == 200
    assert hygiene.load_thresholds(Path("no-such.yaml"))["source"] == "fallback(default)"


def test_cleanup_log_entry_format(tmp_path: Path) -> None:
    log = tmp_path / "cleanup-log.jsonl"
    report = hygiene.hygiene(capacity=ROOT / "ops" / "capacity.yaml", apply=False,
                             log_path=log, operator="pytest")
    assert report["mode"] == "dry-run"
    assert report["deleted"] == []  # dry-run 绝不删
    entry = json.loads(log.read_text("utf-8").splitlines()[-1])
    for key in ("schema", "at", "mode", "operator", "thresholds", "candidates",
                "deleted", "bytes_freed", "dry_run"):
        assert key in entry, key
    assert entry["operator"] == "pytest" and entry["dry_run"] is True


# ---------------------------------------------------------------------------
# ⑤ 容量
# ---------------------------------------------------------------------------


def test_capacity_yaml_is_self_consistent_and_matches_local_sources() -> None:
    report = capacity.check()
    failed = [r for r in report["rows"] if r["status"] == "FAIL"]
    assert report["ok"], failed
    rows = {r["name"]: r for r in report["rows"]}
    for name in ("engine.max_num_seqs == env-doc",
                 "engine.max_num_batched_tokens == env-doc",
                 "engine.gpu_memory_utilization == env-doc",
                 "pacer.max_in_flight == engine.max_num_seqs",
                 "rl.min > engine.max_num_seqs"):
        assert rows[name]["status"] == "PASS", name
    # 远端项必须是 SKIP（本机不连远端）
    assert any(r["name"].startswith("remote[") and r["status"] == "SKIP"
               for r in report["rows"])


def test_capacity_check_catches_inconsistent_config(tmp_path: Path) -> None:
    data = capacity.yaml.safe_load((ROOT / "ops" / "capacity.yaml").read_text("utf-8"))
    data["engine"]["max_num_seqs"] = 32          # > 网关 24 路 → 网关比引擎窄
    data["pacer"]["max_in_flight"] = 16          # 与引擎档位不一致
    data["alerts"]["kv_cache_high"] = 0.5        # 与 pacer.kv_high 不一致
    broken = tmp_path / "capacity.yaml"
    broken.write_text(capacity.yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")

    report = capacity.check(capacity=broken)
    assert not report["ok"]
    failed = {r["name"] for r in report["rows"] if r["status"] == "FAIL"}
    assert "rl.min > engine.max_num_seqs" in failed
    assert "pacer.max_in_flight == engine.max_num_seqs" in failed
    assert "pacer.kv_high == alerts.kv_cache_high" in failed


# ---------------------------------------------------------------------------
# ② 门禁
# ---------------------------------------------------------------------------


def test_policy_gate_passes() -> None:
    row = gate.gate_policy()
    assert row["status"] == gate.PASS, row["detail"]


def test_s3_regression_child_reports_27() -> None:
    if not gate.S3_DIR.is_dir():
        pytest.skip("s3-eval 不在本机")
    runs = gate.DEFAULT_S3_RUNS
    if not runs.is_dir():
        pytest.skip("缺少 s3 产物目录")
    row = gate.gate_s3(runs=runs)
    assert row["status"] in {gate.PASS, gate.FAIL}, row["detail"]
    assert row["extra"]["total"] == 27, row["detail"]


def test_gate_skip_rows_are_not_pass() -> None:
    report = gate.run_gate(skip=("pytest", "redteam", "s3", "policy"))
    statuses = {r["name"]: r["status"] for r in report["rows"]}
    assert statuses["pytest"] == gate.SKIP
    # GPU 两项永远是 SKIP 且带可执行命令
    gpu = [r for r in report["rows"] if "GPU" in r["name"] or "v5 live" in r["name"]]
    assert gpu and all(r["status"] == gate.SKIP and r["command"] for r in gpu)
    assert report["ok"] is True  # 全 SKIP 不算 FAIL，但也不算"全绿"
    assert report["passes"] == 0
