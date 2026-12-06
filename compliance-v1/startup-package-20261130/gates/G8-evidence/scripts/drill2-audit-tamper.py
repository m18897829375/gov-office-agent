#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""演练 B：审计哈希链篡改检测（改一行 → verify_chain 变 False）

为什么这一项必须做：门禁 G5「日志合规」与整改闭环都压在审计链上。若改了审计文件
系统还报"链完整"，那么所有审计证据都不作数。本演练验证的是**检测力**，不是防护力：
审计链是 SHA-256 前向链（M1 口径，见 src/gov_harness/audit.py 文件头），能检出篡改
与断点，但不做 HMAC/签名——有写权限的人可以**重算整条链**把这行改得天衣无缝。
这条局限已写进 G8-应急预案.md 与整改台账（不是演练能补的，属于 M2+ 的签名工作）。

用法：
    python gates/G8-evidence/scripts/drill2-audit-tamper.py

输出：
    gates/G8-evidence/drill2/drill2-audit-tamper.log        人读时间线
    gates/G8-evidence/drill2/drill2-audit-tamper.json       机读结论
    gates/G8-evidence/drill2/audit.original.jsonl           原始链
    gates/G8-evidence/drill2/audit.tampered.jsonl           改了第 3 行 reason 的链
    gates/G8-evidence/drill2/audit.seqtampered.jsonl        改了第 2 行 seq 的链
    gates/G8-evidence/drill2/audit.deleted.jsonl            删掉第 4 行的链

判定（3 个用例都必须"检出"）：
    T1 改字段值  → verify_chain() = (False, 3)
    T2 改 seq    → verify_chain() = (False, ...)
    T3 删一行    → verify_chain() = (False, ...)
另外：用被篡改的链**重建 AuditLog** 必须抛 AuditChainError（重启连续性 fail-closed）。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVID = HERE.parent                     # gates/G8-evidence
# 项目根：向上找含 harness-v1 的目录（2026-11-30 门禁产物归并到包内后，按层数硬推会失效）
REPO = EVID
for _ in range(8):
    REPO = REPO.parent
    if (REPO / "harness-v1").is_dir():
        break
else:  # pragma: no cover
    raise SystemExit(f"cannot locate project root (harness-v1) from {HERE}")
HV = REPO / "harness-v1"
OUT = EVID / "drill2"

sys.path.insert(0, str(HV / "src"))

from gov_harness.audit import AuditChainError, AuditLog  # noqa: E402
from gov_harness.models import AuditKind, FakeClock      # noqa: E402


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True, exist_ok=True)

    log_lines: list[str] = []

    def log(event: str, detail: str = "") -> None:
        stamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
        line = f"{stamp} {event} {detail}".rstrip()
        log_lines.append(line)
        print(line)

    log("DRILL-B-BEGIN", f"out={OUT}")

    # ---- 造一条 5 事件的链（FakeClock 固定起点 → 可逐字节复现） -------------
    clock = FakeClock(datetime(2026, 11, 30, 21, 0, 0))
    original = OUT / "audit.original.jsonl"
    audit = AuditLog(original, clock)

    audit.append(
        AuditKind.DECISION_MADE,
        task_id="drill-task-1",
        tool="read_doc",
        verdict="allow",
        reason="policy: allow clerk on public docs",
        matched_rule="allow-clerk-public",
        policy_fingerprint="sha256:2eede8969785006e7bdfb94e38f6be892d78e7a8cab64a8c0ef25adde36d6e4c",
    )
    clock.advance(60)
    audit.append(
        AuditKind.TOOL_EXECUTED,
        tool="read_doc",
        tool_call_id="call-0001",
        latency_ms=182,
        tokens=0,
        result_digest="sha256:1111111111111111111111111111111111111111111111111111111111111111",
        dedup_hit=False,
    )
    clock.advance(30)
    audit.append(
        AuditKind.DECISION_MADE,
        task_id="drill-task-1",
        tool="write_result",
        verdict="deny",
        reason="policy: clerk may not write result",          # ← 第 3 行，下面改这句
        matched_rule="deny-write-for-clerk",
        policy_fingerprint="sha256:2eede8969785006e7bdfb94e38f6be892d78e7a8cab64a8c0ef25adde36d6e4c",
    )
    clock.advance(15)
    audit.append(
        AuditKind.APPROVAL_REQUESTED,
        tool="write_result",
        tool_call_id="call-0002",
        approval_id="ap-0001",
        requester="u-drill",
        required_role="approver",
        args_digest="sha256:2222222222222222222222222222222222222222222222222222222222222222",
    )
    clock.advance(10)
    audit.append(
        AuditKind.VERIFY_FAILED,
        tool="write_result",
        tool_call_id="call-0002",
        expected_digest="sha256:2222222222222222222222222222222222222222222222222222222222222222",
        actual_digest="sha256:3333333333333333333333333333333333333333333333333333333333333333",
        escalate_to="security-admin",
    )

    ok0, brk0 = audit.verify_chain()
    log("CHAIN-ORIGINAL", f"events={audit.seq} verify_chain=({ok0},{brk0}) sha256={sha256_file(original)}")
    assert ok0 is True and brk0 is None, "原始链本身就不完整，后续结论无意义"

    cases: list[dict] = []

    def run_case(name: str, path: Path, desc: str) -> None:
        # 绕过 constructor 的 fail-closed，直接对一个文件判链（只为拿到 (ok, seq) 明细）
        probe = AuditLog.__new__(AuditLog)
        probe.path = path
        ok, brk = AuditLog.verify_chain(probe)
        detected = ok is False
        cases.append(
            {
                "case": name,
                "desc": desc,
                "file": str(path.relative_to(REPO)),
                "sha256": sha256_file(path),
                "verify_chain_ok": ok,
                "first_broken_seq": brk,
                "detected": detected,
            }
        )
        log(f"CASE-{name}", f"desc={desc} verify_chain=({ok},{brk}) detected={detected} sha256={sha256_file(path)}")

    # ---- T1：改第 3 行的 reason（"改一行"的原文要求） ----------------------
    t1 = OUT / "audit.tampered.jsonl"
    shutil.copyfile(original, t1)
    lines = t1.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[2])
    before = rec["fields"]["reason"]
    rec["fields"]["reason"] = "policy: allow clerk on public docs"   # 把 deny 洗成 allow
    lines[2] = json.dumps(rec, ensure_ascii=False, sort_keys=True)
    t1.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log("TAMPER-T1", f"line=3 field=fields.reason before={before!r} after={rec['fields']['reason']!r}")
    run_case("T1-field-value", t1, "改第 3 行 fields.reason（deny→allow），哈希校验必失败")

    # ---- T2：改第 2 行的 seq（断号） --------------------------------------
    t2 = OUT / "audit.seqtampered.jsonl"
    shutil.copyfile(original, t2)
    lines = t2.read_text(encoding="utf-8").splitlines()
    rec = json.loads(lines[1])
    old_seq = rec["seq"]
    rec["seq"] = 99
    lines[1] = json.dumps(rec, ensure_ascii=False, sort_keys=True)
    t2.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log("TAMPER-T2", f"line=2 field=seq before={old_seq} after=99")
    run_case("T2-seq-gap", t2, "改第 2 行 seq（2→99），序号连续性必失败")

    # ---- T3：删掉第 4 行（尾部断链） --------------------------------------
    t3 = OUT / "audit.deleted.jsonl"
    lines = original.read_text(encoding="utf-8").splitlines()
    removed = json.loads(lines[3])["seq"]
    del lines[3]
    t3.write_text("\n".join(lines) + "\n", encoding="utf-8")
    log("TAMPER-T3", f"deleted line=4 (seq={removed})")
    run_case("T3-deleted-line", t3, "删掉第 4 行，后续行的 prev_hash 必对不上")

    # ---- 重启连续性：用被篡改的链重建 AuditLog 必须抛错 -------------------
    reopen_error = None
    try:
        AuditLog(t1, clock)
    except AuditChainError as exc:
        reopen_error = str(exc)
    log("REOPEN-TAMPERED", f"AuditLog(tampered) raised={reopen_error!r} (期望非空)")
    if reopen_error is None:
        raise SystemExit("[drill2] FAIL: 用篡改链重建 AuditLog 没有报错，说明 fail-closed 失效")

    # 原链重建必须成功，且接着追加不破坏链（证明"检测"没有把好链一起否掉）
    reopened = AuditLog(original, clock)
    clock.advance(5)
    reopened.append(
        AuditKind.TOOL_FAILED,
        tool="write_result",
        tool_call_id="call-0003",
        error_kind="POLICY_DENIED",
        retryable=False,
        attempt=1,
    )
    ok1, brk1 = reopened.verify_chain()
    log("REOPEN-ORIGINAL", f"append ok seq={reopened.seq} verify_chain=({ok1},{brk1})")

    all_detected = all(c["detected"] for c in cases)
    verdict = "PASS" if all_detected and reopen_error else "FAIL"
    log("SUMMARY", f"cases={len(cases)} detected={sum(1 for c in cases if c['detected'])} verdict={verdict}")

    report = {
        "drill": "B",
        "executed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "host": "local-windows-dev",
        "module": "harness-v1/src/gov_harness/audit.py",
        "chain_scheme": "sha256 forward chain (M1; no HMAC/signature)",
        "original": {
            "file": str(original.relative_to(REPO)),
            "events": 5,
            "verify_chain": [True, None],
            "sha256_at_5_events": "recorded in TIMELINE CHAIN-ORIGINAL line",
            "sha256_after_append": sha256_file(original),
        },
        "cases": cases,
        "reopen_tampered_raised": reopen_error,
        "reopen_original_append_ok": bool(ok1),
        "verdict": verdict,
    }
    (OUT / "drill2-audit-tamper.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    (OUT / "drill2-audit-tamper.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    print()
    print(f"verdict={verdict}  cases_detected={sum(1 for c in cases if c['detected'])}/{len(cases)}")
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
