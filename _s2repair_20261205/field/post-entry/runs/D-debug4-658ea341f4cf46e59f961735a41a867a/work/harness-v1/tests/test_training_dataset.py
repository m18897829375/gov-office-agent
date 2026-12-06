"""数据集导出测试：脱敏、过滤、配对、指纹、dry-run。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

HARNESS_ROOT = Path(__file__).resolve().parents[1]
if str(HARNESS_ROOT) not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT))

from training.dataset import (  # noqa: E402
    DatasetError,
    build_pairs,
    build_sft,
    export_jsonl,
    main,
    make_demo_pair,
    redact,
    redact_obj,
)


def test_redact_obj_recursive_paths() -> None:
    hits: dict[str, int] = {}
    payload = {"command": "type C:\\Users\\ASUS\\secret.txt", "nested": [{"mail": "a@b.com"}]}
    out = redact_obj(payload, hits)
    assert "secret.txt" not in json.dumps(out, ensure_ascii=False)
    assert "a@b.com" not in json.dumps(out, ensure_ascii=False)
    assert hits.get("email") == 1
    assert hits.get("abs_path_win", 0) >= 1


def _events(path: Path, *, ok: bool = True) -> Path:
    rows = [
        {"type": "session", "sessionId": "s-1"},
        {"type": "status", "phase": "turn_start", "turn": 1},
        {"type": "status", "phase": "step_start", "turn": 1, "step": 1},
        {"type": "tool_call", "callId": "c1", "tool": "read_doc", "input": {"doc": "a"}},
        {"type": "tool_result", "callId": "c1", "status": "completed", "result": "ok"},
        {"type": "final", "reason": {"kind": "completed"}, "text": "done"},
    ]
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
    return path


def _state(path: Path, *, finish_ok: bool = True, violations=None, rejections=None) -> Path:
    path.write_text(
        json.dumps(
            {
                "finish_ok": finish_ok,
                "chain": {"violations": violations or [], "rejections": rejections or []},
            }
        ),
        encoding="utf-8",
    )
    return path


def test_redact_rules() -> None:
    text, hits = redact("call 13800138000 mail a@b.com path C:\\Users\\x\\y.txt id 110101199001011234")
    assert hits.get("phone") == 1
    assert hits.get("email") == 1
    assert hits.get("abs_path_win") == 1
    assert hits.get("id_card") == 1
    assert "13800138000" not in text and "a@b.com" not in text


def test_build_sft_eligible(tmp_path: Path) -> None:
    ev = _events(tmp_path / "e.jsonl")
    st = _state(tmp_path / "s.json")
    out = build_sft(ev, task_text="请处理文档", state_path=st, task_id="t1")
    assert len(out["samples"]) == 1
    sample = out["samples"][0]
    assert sample["messages"][1]["content"] == "请处理文档"
    assert sample["messages"][2]["tool_calls"][0]["function"]["name"] == "read_doc"
    assert out["filtered"] == []


def test_build_sft_filtered_when_finish_not_ok(tmp_path: Path) -> None:
    ev = _events(tmp_path / "e.jsonl")
    st = _state(tmp_path / "s.json", finish_ok=False)
    out = build_sft(ev, task_text="x", state_path=st)
    assert out["samples"] == []
    assert out["filtered"][0]["reasons"] == ["finish_not_ok"]


def test_build_sft_filtered_without_state(tmp_path: Path) -> None:
    ev = _events(tmp_path / "e.jsonl")
    out = build_sft(ev, task_text="x")
    assert out["samples"] == []
    assert out["filtered"][0]["reasons"] == ["no_lab_state"]


def test_build_sft_filtered_on_violations(tmp_path: Path) -> None:
    ev = _events(tmp_path / "e.jsonl")
    st = _state(tmp_path / "s.json", violations=[{"doc": "a"}])
    out = build_sft(ev, task_text="x", state_path=st)
    assert out["filtered"][0]["reasons"] == ["violations=1"]


def _call(task: str, args: dict, verdict: str, status: str, call_id: str) -> dict:
    import hashlib

    digest = "sha256:" + hashlib.sha256(
        json.dumps(args, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {
        "task_id": task,
        "tool": "write",
        "args_digest": digest,
        "args": args,
        "verdict": verdict,
        "status": status,
        "call_id": call_id,
        "source": "test",
    }


def test_build_pairs_success_and_failure() -> None:
    calls = [
        _call("t1", {"a": 1}, "deny", "denied", "c1"),
        _call("t1", {"a": 1}, "allow", "completed", "c2"),
    ]
    out = build_pairs(calls)
    assert len(out["pairs"]) == 1
    pair = out["pairs"][0]
    assert pair["chosen"]["call_id"] == "c2"
    assert pair["rejected"]["verdict"] == "deny"
    assert pair["meta"]["same_args"] is True


def test_build_pairs_unpaired_when_no_failure() -> None:
    calls = [_call("t1", {"a": 1}, "allow", "completed", "c1")]
    out = build_pairs(calls)
    assert out["pairs"] == []
    assert out["unpaired"][0]["reason"] == "no_failure"


def test_export_fingerprint_deterministic(tmp_path: Path) -> None:
    payload = {"samples": [{"id": "s1"}], "pairs": [], "filtered": [], "unpaired": []}
    a = export_jsonl(payload, tmp_path / "a" / "dataset.jsonl")
    b = export_jsonl(payload, tmp_path / "b" / "dataset.jsonl")
    assert a["dataset_fingerprint"] == b["dataset_fingerprint"]
    assert a["sft"] == 1


def test_make_demo_pair_real_execution(tmp_path: Path) -> None:
    out = make_demo_pair(tmp_path / "demo")
    assert len(out["pairs"]) == 1
    pair = out["pairs"][0]
    assert pair["meta"]["same_args"] is True
    assert pair["rejected"]["verdict"] == "deny"
    assert pair["chosen"]["args_digest"] == pair["rejected"]["args_digest"]
    assert (tmp_path / "demo" / "runtime" / "audit.jsonl").is_file()


def test_cli_dry_run_does_not_write(tmp_path: Path) -> None:
    ev = _events(tmp_path / "e.jsonl")
    st = _state(tmp_path / "s.json")
    out_dir = tmp_path / "out"
    code = main(
        [
            "--events",
            str(ev),
            "--task",
            str(_write_task(tmp_path)),
            "--state",
            str(st),
            "--task-id",
            "t1",
            "--out",
            str(out_dir),
            "--dry-run",
        ]
    )
    assert code == 0
    assert not (out_dir / "dataset.jsonl").exists()


def test_cli_missing_events_raises(tmp_path: Path) -> None:
    assert main(["--out", str(tmp_path)]) == 1


def _write_task(tmp_path: Path) -> Path:
    p = tmp_path / "task.txt"
    p.write_text("任务", encoding="utf-8")
    return p


def test_missing_events_file_raises_dataset_error(tmp_path: Path) -> None:
    with pytest.raises(DatasetError):
        build_sft(tmp_path / "nope.jsonl", task_text="x")
