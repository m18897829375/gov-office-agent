#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""确定性采样 + PII 脱敏的测试（T31 = T-20 剩余缺口）。

重点验证两条性质：
1. **确定性**：同一 (seed, task_id, call_id) 多次运行判定相同；
2. **脱敏在序列化之前**：嵌套 JSON 与 Windows 路径都不得残留。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from obs.sample import (  # noqa: E402
    REDACTED,
    process_files,
    process_records,
    redact_obj,
    redact_text,
    sample_score,
    should_sample,
)


def _records(n: int, tenant: str = "t1") -> list[dict]:
    return [
        {"task_id": f"task-{i % 17}", "step": i, "tenant_id": tenant, "text": f"记录 {i}"}
        for i in range(n)
    ]


def test_sample_score_is_deterministic_and_bounded() -> None:
    a = sample_score(7, "task-1", "call-1")
    b = sample_score(7, "task-1", "call-1")
    assert a == b
    assert 0.0 <= a < 1.0


def test_should_sample_edges_and_invalid_rate() -> None:
    assert should_sample(0, "t", "c", 0.0) is False
    assert should_sample(0, "t", "c", 1.0) is True
    with pytest.raises(ValueError):
        should_sample(0, "t", "c", 1.5)
    with pytest.raises(ValueError):
        should_sample(0, "t", "c", -0.1)


def test_sampling_is_deterministic_across_runs() -> None:
    first = process_records(_records(200), rate=0.25, seed=42)
    second = process_records(_records(200), rate=0.25, seed=42)
    assert first.sampled == second.sampled
    assert first.records == second.records
    assert first.redaction_hits == second.redaction_hits


def test_sampling_rate_is_close_on_large_input() -> None:
    result = process_records(_records(4000), rate=0.2, seed=1)
    actual = result.sampled / result.total
    assert 0.16 <= actual <= 0.24, actual


def test_records_without_ids_do_not_degenerate() -> None:
    """真实事件/审计行可能没有 task_id/call_id；不能整文件同判。"""
    records = [{"text": f"r{i}"} for i in range(2000)]
    result = process_records(records, rate=0.2, seed=1)
    actual = result.sampled / result.total
    assert 0.15 <= actual <= 0.25, actual
    # 同一输入重跑，采样集合一致
    again = process_records(records, rate=0.2, seed=1)
    assert [r["text"] for r in result.records] == [r["text"] for r in again.records]


def test_event_shape_keys_are_used_when_present() -> None:
    """audit 行的 body.task_id / body.tool_call_id 应被用作采样键。"""
    base = {"kind": "decision.made", "body": {"task_id": "task-x", "tool_call_id": "tc-1"}}
    result = process_records([base], rate=1.0, seed=0)
    assert result.sampled == 1


def test_redact_text_covers_common_pii() -> None:
    text = "联系 13812345678，身份证 11010519491231002X，邮箱 a.b@example.com，密钥 sk-abcdefgh12345678"
    out, hits = redact_text(text)
    assert REDACTED in out
    assert "13812345678" not in out
    assert "11010519491231002X" not in out
    assert "a.b@example.com" not in out
    assert "sk-abcdefgh12345678" not in out
    assert set(hits) >= {"id_card", "phone", "email", "api_key"}


def test_redact_obj_is_recursive_and_paths_do_not_leak() -> None:
    payload = {
        "nested": {"note": "见 C:\\Users\\ASUS\\Desktop\\secret.txt"},
        "items": ["/root/data/raw.jsonl", {"phone": "13900001111"}],
        "count": 3,
    }
    out, hits = redact_obj(payload)
    dumped = json.dumps(out, ensure_ascii=False)
    assert "secret.txt" not in dumped
    assert "Users\\ASUS" not in dumped  # Windows 路径必须整体替换
    assert "/root/data/raw.jsonl" not in dumped
    assert "13900001111" not in dumped
    assert out["count"] == 3  # 非字符串不动
    assert hits.get("abs_path_win", 0) >= 1
    assert hits.get("abs_path_posix", 0) >= 1


def test_redact_obj_keeps_whitelisted_paths() -> None:
    out, hits = redact_obj({"p": "harness-v1/context/memory.py"})
    assert out["p"] == "harness-v1/context/memory.py"
    assert hits.get("abs_path_posix", 0) == 0


def test_process_files_dry_run_writes_nothing(tmp_path: Path) -> None:
    src = tmp_path / "in.jsonl"
    src.write_text("\n".join(json.dumps(r) for r in _records(20)) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    report = process_files([src], rate=1.0, out=out, dry_run=True)
    assert report["dry_run"] is True
    assert report["records_out"] == 20
    assert not out.exists()


def test_process_files_writes_sample_and_report(tmp_path: Path) -> None:
    src = tmp_path / "in.jsonl"
    rows = _records(50) + [{"task_id": "task-pii", "step": 1, "text": "call 13712345678"}]
    src.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    out = tmp_path / "out"
    report = process_files([src], rate=1.0, seed=3, out=out)
    assert report["records_in"] == 51
    assert report["records_out"] == 51
    sample = (out / "sample.jsonl").read_text(encoding="utf-8")
    assert "13712345678" not in sample
    saved = json.loads((out / "sampling-report.json").read_text(encoding="utf-8"))
    assert saved["redaction_hits"].get("phone", 0) == 1
    assert saved["seed"] == 3


def test_process_files_missing_input_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        process_files([tmp_path / "nope.jsonl"], rate=0.1, out=tmp_path / "o")


def test_empty_input_is_ok(tmp_path: Path) -> None:
    src = tmp_path / "empty.jsonl"
    src.write_text("", encoding="utf-8")
    report = process_files([src], rate=0.5, out=tmp_path / "o")
    assert report["records_in"] == 0
    assert report["records_out"] == 0


# ---------------------------------------------------------------------------
# CLI（子进程级）：证据必须能用这个入口复现
# ---------------------------------------------------------------------------


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "obs" / "sample.py"), *args],
        capture_output=True,
        text=True,
        cwd=str(ROOT),
    )


def _write_events(path: Path, n: int) -> Path:
    rows = [{"task_id": f"task-{i % 11}", "step": i, "text": f"事件 {i}"} for i in range(n)]
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


def test_cli_help_lists_all_flags() -> None:
    done = _run_cli(["--help"])
    assert done.returncode == 0, done.stderr
    for flag in ("--events", "--audit", "--trajectory", "--rate", "--seed", "--out", "--dry-run"):
        assert flag in done.stdout
    assert "确定性采样" in done.stdout


def test_cli_dry_run_writes_nothing(tmp_path: Path) -> None:
    src = _write_events(tmp_path / "in.jsonl", 20)
    out = tmp_path / "out"
    done = _run_cli(["--events", str(src), "--rate", "1.0", "--out", str(out), "--dry-run"])
    assert done.returncode == 0, done.stderr
    assert "in=20" in done.stdout and "dry_run=True" in done.stdout
    assert not out.exists(), "--dry-run 不得落盘"


def test_cli_two_runs_are_byte_identical(tmp_path: Path) -> None:
    src = _write_events(tmp_path / "in.jsonl", 30)
    a, b = tmp_path / "a", tmp_path / "b"
    first = _run_cli(["--events", str(src), "--rate", "0.3", "--seed", "9", "--out", str(a)])
    second = _run_cli(["--events", str(src), "--rate", "0.3", "--seed", "9", "--out", str(b)])
    assert first.returncode == second.returncode == 0, (first.stderr, second.stderr)
    # 样本字节必须一致（报告里的 `out` 字段本来就记录不同输出目录，不参与比较）
    assert (a / "sample.jsonl").read_bytes() == (b / "sample.jsonl").read_bytes()
    ra = json.loads((a / "sampling-report.json").read_text(encoding="utf-8"))
    rb = json.loads((b / "sampling-report.json").read_text(encoding="utf-8"))
    for key in ("records_in", "records_out", "rate_actual", "redaction_hits", "seed"):
        assert ra[key] == rb[key], key


def test_cli_rate_zero_and_one(tmp_path: Path) -> None:
    src = _write_events(tmp_path / "in.jsonl", 25)
    zero = _run_cli(["--events", str(src), "--rate", "0", "--out", str(tmp_path / "z")])
    assert zero.returncode == 0, zero.stderr
    assert "out=0" in zero.stdout
    assert (tmp_path / "z" / "sample.jsonl").read_text(encoding="utf-8") == ""

    one = _run_cli(["--events", str(src), "--rate", "1", "--out", str(tmp_path / "o")])
    assert one.returncode == 0, one.stderr
    assert "out=25" in one.stdout
    assert len((tmp_path / "o" / "sample.jsonl").read_text(encoding="utf-8").splitlines()) == 25


def test_cli_requires_input_and_out(tmp_path: Path) -> None:
    no_input = _run_cli(["--rate", "0.1"])
    assert no_input.returncode != 0
    assert "至少提供一个" in no_input.stderr

    src = _write_events(tmp_path / "in.jsonl", 3)
    no_out = _run_cli(["--events", str(src), "--rate", "0.1"])
    assert no_out.returncode != 0
    assert "必须提供 --out" in no_out.stderr
