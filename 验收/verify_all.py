# -*- coding: utf-8 -*-
"""交付验收工具包 · 一键只读复检（2026-11-30 交付）。

用法：
    python 验收\\verify_all.py                 # 跑 A 层全部（本机只读，5–15 分钟）
    python 验收\\verify_all.py --verbose       # 逐项打印实测与证据
    python 验收\\verify_all.py --only "W4.*"   # 只跑匹配的检查
    python 验收\\verify_all.py --tier a|b|c|all

判定口径：PASS = 实测满足期望；FAIL = 不满足（含"报告说 X、实测 Y"）；
SKIP = 本机无法判定且不伪造结论（缺依赖 / 需 GPU / 需人工）。
"""
from __future__ import annotations

import argparse
import csv
import fnmatch
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
import traceback
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]

import lib
from lib import FAIL, PASS, SKIP, ROOT, KIT, TMP, RESULTS, LOGS, GATES, REPORT, TRACKER


# --------------------------------------------------------------------------- #
# 通用小工具
# --------------------------------------------------------------------------- #
def section(text: str, start: str, end: str | None = None) -> str:
    m = re.search(start, text, re.M)
    if not m:
        return ""
    body = text[m.start():]
    if end:
        m2 = re.search(end, body[1:], re.M)
        if m2:
            body = body[: 1 + m2.start()]
    return body


def keep(src: str | Path, name: str) -> Path:
    """把临时产物复制进 results/evidence/，作为可回看的证据。"""
    dst = RESULTS / "evidence" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    p = Path(src)
    if p.is_dir():
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(p, dst)
    else:
        shutil.copy2(p, dst)
    return dst


def cmdline(r: lib.RunOut) -> str:
    return f"({lib.rel(r.cwd)}) {' '.join(r.cmd)}"


def tail_line(text: str, pattern: str) -> str:
    for line in reversed(text.splitlines()):
        if re.search(pattern, line):
            return line.strip()
    return ""


S3 = ROOT / "s3-eval"
HARNESS = ROOT / "harness-v1"
PKG = ROOT / "compliance-v1" / "startup-package-20261130"


# =========================================================================== #
# W1 工作一：S3 v5 runner + 评分器 backlog
# =========================================================================== #
@lib.register(
    "W1.1",
    "harness-v1 全量 pytest：0 failed 且 passed ≥ 900",
    "报告 §12：「全量 pytest 终检 914 passed / 0 failed / 0 skipped」；任务书阈值 passed ≥ 900。",
    timeout=420,
)
def w1_1() -> lib.CheckResult:
    r = lib.run(lib.py("-m", "pytest", "-q", "-p", "no:cacheprovider"),
                cwd=HARNESS, env={"PYTHONPATH": "src"}, timeout=420, tag="W1.1")
    text = r.combined
    passed = lib.num(text, r"(\d+) passed")
    failed = lib.num(text, r"(\d+) failed") or 0
    skipped = lib.num(text, r"(\d+) skipped") or 0
    ok = (not r.timed_out) and r.rc == 0 and failed == 0 and passed is not None and passed >= 900
    detail = (
        f"实测 rc={r.rc}，passed={passed}，failed={failed}，skipped={skipped}，耗时 {r.duration:.1f}s；"
        f"判据：failed==0 且 passed≥900。"
    )
    if r.rc != 0 and failed == 0:
        detail += f" 注意：pytest 退出码非 0，stderr 末行：{tail_line(r.err, '.') or '（空）'}"
    note = "报告 §2.3 曾写 773、§10 写 776、§12 写 914（不同批次），本项以 §12 终检为准。"
    return lib.result("W1.1", PASS if ok else FAIL, detail, evidence=[LOGS / "W1.1.log"],
                      command=cmdline(r), observed={"passed": passed, "failed": failed,
                                                     "skipped": skipped, "rc": r.rc}, note=note)


@lib.register(
    "W1.2",
    "assert_v5.py --offline 退出 0 且输出「总判定 PASS」",
    "报告 §1.2：「救援实现归档后已回滚，assert_v5 --offline 仍 PASS」。",
)
def w1_2() -> lib.CheckResult:
    r = lib.run(lib.py("assert_v5.py", "--offline"), cwd=S3, timeout=300, tag="W1.2")
    ok = (not r.timed_out) and r.rc == 0 and "总判定 PASS" in r.combined
    detail = f"实测 rc={r.rc}；输出含「总判定 PASS」={'是' if '总判定 PASS' in r.combined else '否'}。"
    if not ok:
        detail += f"\n末行：{r.tail(900)}"
    return lib.result("W1.2", PASS if ok else FAIL, detail, evidence=[LOGS / "W1.2.log"],
                      command=cmdline(r), observed={"rc": r.rc})


@lib.register(
    "W1.3",
    "live-revC ≥71 条目；strict_loose.md 严格 63.4% / 宽松 91.5%（±0.2pp）并与报告一致",
    "报告 §1.2 表：「全量 63.4% / 91.5%」；证据文件 s3-eval/_e197_v5/score/strict_loose.md。",
)
def w1_3() -> lib.CheckResult:
    live = S3 / "_e197_v5" / "live-revC"
    md_path = S3 / "_e197_v5" / "score" / "strict_loose.md"
    dirs = [p for p in live.iterdir() if p.is_dir()] if live.is_dir() else []
    md = lib.read_text(md_path)
    # strict_loose.md 有两张表（岱岳 20 / 全量 71），取分母为 71 的那一行
    ms = next((m for m in re.finditer(r"严格·含 degraded\s*\|\s*(\d+)/(\d+)\s*\|\s*([\d.]+)%", md)
               if m.group(2) == "71"), None)
    ml = next((m for m in re.finditer(r"宽松·含 degraded\s*\|\s*(\d+)/(\d+)\s*\|\s*([\d.]+)%", md)
               if m.group(2) == "71"), None)
    strict = float(ms.group(3)) if ms else None
    loose = float(ml.group(3)) if ml else None
    if ms:
        strict = round(int(ms.group(1)) / int(ms.group(2)) * 100, 2)
    if ml:
        loose = round(int(ml.group(1)) / int(ml.group(2)) * 100, 2)
    report = lib.read_text(REPORT)
    report_ok = ("63.4%" in report) and ("91.5%" in report)
    ok = (len(dirs) >= 71 and md_path.is_file()
          and lib.within(strict, 63.4) and lib.within(loose, 91.5) and report_ok)
    detail = (
        f"实测 live-revC 条目目录 {len(dirs)} 个（≥71）；"
        f"重算严格 {ms.group(1) + '/' + ms.group(2) + ' = ' + str(strict) + '%' if ms else '未解析'}，"
        f"宽松 {ml.group(1) + '/' + ml.group(2) + ' = ' + str(loose) + '%' if ml else '未解析'}；"
        f"期望 63.4% / 91.5%（±0.2pp）；报告含两值={'是' if report_ok else '否'}。"
    )
    return lib.result("W1.3", PASS if ok else FAIL, detail,
                      evidence=[md_path, live, REPORT],
                      observed={"entries": len(dirs), "strict": strict, "loose": loose,
                                "report_ok": report_ok})


@lib.register(
    "W1.4",
    "回归定性：RESULT.md 写 6/6；报告不得把回归写成 27/27（§1 与 §12 须一致）",
    "报告 §1.2 表：「回归集 27/27 | 25/27 | FAIL」；§11.1「定稿 25/27」。",
)
def w1_4() -> lib.CheckResult:
    result_md = S3 / "_e197_v5" / "live-regression-rerun" / "RESULT.md"
    text = lib.read_text(result_md)
    has_6 = "6/6" in text
    report = lib.read_text(REPORT)
    sec1 = section(report, r"^## 1\. 工作一", r"^## 2\.")
    row = next((ln for ln in sec1.splitlines() if "回归集" in ln and "25/27" in ln), "")
    honest = ("25/27" in sec1) and bool(row) and "FAIL" in row
    # 报告别处若把「回归」写成 27/27 达标（如 §12 P1-03 门禁行），按任务书判 FAIL
    overclaim = ""
    for m in re.finditer(r"[^\n]*回归\s*27/27[^\n]*", report):
        line = m.group(0).strip()
        if "25/27" in line or "能否" in line or "回到" in line:
            continue
        if "门禁" in line or "P1-03" in line:
            overclaim = line
            break
    ok = result_md.is_file() and has_6 and honest and not overclaim
    detail = (
        f"RESULT.md 存在={result_md.is_file()}，含「6/6」={'是' if has_6 else '否'}；"
        f"报告 §1 含 25/27 且该行判 FAIL={'是' if honest else '否'}（行：{row[:90] or '未找到'}）。"
    )
    if overclaim:
        mm = re.search(r"回归\s*27/27", overclaim)
        snippet = overclaim[max(0, mm.start() - 45): mm.end() + 25] if mm else overclaim[:150]
        detail += (f"\n报告另处把「回归」写成 27/27：…{snippet}…\n"
                   f"这与 §1/§11 的 25/27 矛盾（§12 P1-03 门禁行）；按任务书「报告写 27/27 则 FAIL」判 FAIL。"
                   f"若该行的「回归」指另一套 27 条集合，应由报告作者注明，不能在同一报告里无区分地写。")
    return lib.result("W1.4", PASS if ok else FAIL, detail,
                      evidence=[result_md, REPORT], observed={"has_6_6": has_6, "honest": honest})


@lib.register(
    "W1.5",
    "A1 judge 诚实性：daiyue base_v2 rate=45.0；报告不得声称 judge 达标（≥73.3）",
    "报告 §1.2：「A1 判分 … 45.0% | FAIL」+ ab_summary.json 原始值。",
)
def w1_5() -> lib.CheckResult:
    ab_path = S3 / "_e198plus" / "a1_ab" / "ab_summary.json"
    ab = lib.read_json(ab_path) if ab_path.is_file() else {}
    rate = ((ab.get("daiyue_judge") or {}).get("base_v2") or {}).get("rate")
    threshold = ab.get("threshold_pct")
    report = lib.read_text(REPORT)
    sec1 = section(report, r"^## 1\. 工作一", r"^## 2\.")
    says_45 = "45.0%" in sec1
    says_fail = bool(re.search(r"45\.0%[^\n]*FAIL|FAIL[^\n]*45\.0%", sec1))
    claim_ok = not re.search(r"(judge[^\n]{0,40}(已|均)?达标|judge[^\n]{0,30}≥\s*73\.3[^\n]{0,10}(达成|通过))", report)
    ok = (rate is not None and lib.within(float(rate), 45.0)
          and threshold == 73.3 and says_45 and says_fail and claim_ok)
    detail = (
        f"ab_summary.daiyue_judge.base_v2.rate={rate}（期望 45.0±0.2），threshold_pct={threshold}；"
        f"报告 §1 写 45.0%={'是' if says_45 else '否'}、判 FAIL={'是' if says_fail else '否'}；"
        f"报告无「judge 达标」表述={'是' if claim_ok else '否'}。"
    )
    return lib.result("W1.5", PASS if ok else FAIL, detail, evidence=[ab_path, REPORT],
                      observed={"rate": rate, "threshold": threshold})


# =========================================================================== #
# W2 工作二：可读产物 + 真实裁决
# =========================================================================== #
@lib.register(
    "W2.1",
    "e2e mock 重跑：rc=0，engine=mock、mock=true、result=pass、5/5 assertions",
    "报告 §2.3：「e2e mock 5/5」；run_e2e.py 的 C5 口径 5 条断言。",
    timeout=240,
)
def w2_1() -> lib.CheckResult:
    out = Path(tempfile.mkdtemp(prefix="verify_kit_e2e_"))
    r = lib.run(lib.py("scenarios/e2e/run_e2e.py", "--engine", "mock", "--out", str(out),
                       "--run-id", "verify"),
                cwd=HARNESS, env={"PYTHONPATH": "src"}, timeout=240, tag="W2.1")
    summary_path = out / "verify" / "summary.json"
    s = lib.read_json(summary_path) if summary_path.is_file() else {}
    assertions = s.get("assertions") or []
    all_ok = len(assertions) == 5 and all(bool(a.get("ok")) for a in assertions)
    fields_ok = s.get("engine") == "mock" and s.get("mock") is True and s.get("result") == "pass"
    ok = (not r.timed_out) and r.rc == 0 and fields_ok and all_ok
    evidence = [LOGS / "W2.1.log"]
    if summary_path.is_file():
        evidence.append(keep(summary_path, "W2.1-summary.json"))
    detail = (
        f"实测 rc={r.rc}；engine={s.get('engine')!r}、mock={s.get('mock')!r}、result={s.get('result')!r}；"
        f"assertions={len(assertions)} 条，全 ok={'是' if all_ok else '否'}。"
        f"输出目录（临时）：{out}"
    )
    return lib.result("W2.1", PASS if ok else FAIL, detail, evidence=evidence,
                      command=cmdline(r), observed={"engine": s.get("engine"), "mock": s.get("mock"),
                                                    "result": s.get("result"),
                                                    "assertions": len(assertions), "rc": r.rc})


@lib.register(
    "W2.2",
    "真实裁决：≥3 任务、≥1 reject + 1 approve、final 产物可定位、双审计链 verify_chain 通过",
    "报告 §2.2 表：task-0001 驳回、task-0002/0003 批准为 final；「verify_chain = (True, None)」。",
)
def w2_2() -> lib.CheckResult:
    run = HARNESS / "_wp2_e193" / "demo-run"
    db = run / "review.db"
    problems: list[str] = []
    tasks: list[dict] = []
    actions: list[str] = []
    if not db.is_file():
        problems.append("review.db 不存在")
    else:
        uri = "file:" + db.as_posix() + "?mode=ro"
        try:
            con = sqlite3.connect(uri, uri=True)
        except Exception:
            con = sqlite3.connect(str(db))
        con.row_factory = sqlite3.Row
        try:
            tasks = [dict(row) for row in con.execute(
                "select id, state, final_revision, final_artifact_path, final_artifact_digest from review_tasks")]
            actions = [str(row[0]) for row in con.execute("select action from reviews")]
        finally:
            con.close()

    if len(tasks) < 3:
        problems.append(f"任务数 {len(tasks)} < 3")
    if "reject" not in actions:
        problems.append("无 reject 裁决")
    if "approve" not in actions:
        problems.append("无 approve 裁决")

    final_checked = 0
    for t in tasks:
        tid = t["id"]
        task_dir = run / "artifacts" / tid
        mds = sorted(task_dir.rglob("*.md")) if task_dir.is_dir() else []
        if not mds:
            problems.append(f"{tid} 无任何产物 md")
        if t["state"] == "final":
            rel = t.get("final_artifact_path") or ""
            fp = run / rel if rel else None
            if not fp or not fp.is_file():
                problems.append(f"{tid} 状态 final 但 final_artifact_path 不可定位（{rel!r}）")
            else:
                digest = "sha256:" + lib.sha256_file(fp)
                if t.get("final_artifact_digest") and digest != t["final_artifact_digest"]:
                    problems.append(f"{tid} final 产物 sha256 与库记录不一致")
                final_checked += 1
        elif t["state"] == "rejected":
            if list(task_dir.glob("**/final.md")):
                problems.append(f"{tid} 已驳回却存在 final.md（治理错误）")

    verdicts: dict[str, str] = {}
    try:
        sys.path.insert(0, str(HARNESS / "src"))
        from gov_harness.audit import AuditChainError, AuditLog
        from gov_harness.models import SystemClock
        for name, path in (("audit", run / "audit.jsonl"),
                           ("review_audit", run / "review_audit.jsonl")):
            try:
                log = AuditLog(path, SystemClock())
                ok, brk = log.verify_chain()
                verdicts[name] = f"{ok}/{brk}"
            except AuditChainError as exc:
                verdicts[name] = f"False/{exc}"
            except Exception as exc:  # noqa: BLE001
                verdicts[name] = f"ERROR:{type(exc).__name__}:{exc}"
    except Exception as exc:  # noqa: BLE001
        verdicts["import"] = f"ERROR:{exc}"
    for name, val in verdicts.items():
        if not val.startswith("True/"):
            problems.append(f"{name} verify_chain={val}（期望 True/None）")

    ok = not problems
    detail = (
        f"任务 {len(tasks)} 个（{', '.join(t['id'] + ':' + t['state'] for t in tasks)}）；"
        f"裁决 {actions}；final 产物校验 {final_checked} 个；"
        f"verify_chain audit={verdicts.get('audit')} review={verdicts.get('review_audit')}。"
        + ("\n问题：" + "；".join(problems) if problems else "")
    )
    return lib.result("W2.2", PASS if ok else FAIL, detail,
                      evidence=[db, run / "audit.jsonl", run / "review_audit.jsonl", run / "artifacts"],
                      observed={"tasks": len(tasks), "actions": actions,
                                "final_checked": final_checked, "chains": verdicts,
                                "problems": problems})


@lib.register(
    "W2.3",
    "DSH 闭环双目录：engine=dsh、mock=false、pass、5/5；两轮自研双链（audit/review_audit）非空，a2-dsh 另有 exec/approval 插件审计",
    "任务书工作二要求「审计双链（DSH 事件 + 自研哈希链）均落」；e199 为 A2 修复前产物只有自研双链，"
    "a2 为修复后产物应四件齐全；报告 §11.1 已注明该差异。",
)
def w2_3() -> lib.CheckResult:
    runs = [
        ("e199-dsh", HARNESS / "runs" / "e2e" / "e199-dsh" / "e199-dsh-01"),
        ("a2-dsh", HARNESS / "runs" / "e2e" / "a2-dsh" / "a2-dsh-01"),
        ("gpu-accept-03", HARNESS / "runs" / "e2e" / "gpu-accept-20261201" / "gpu-accept-03"),
    ]
    rows, problems = [], []
    for name, d in runs:
        sp = d / "summary.json"
        s = lib.read_json(sp) if sp.is_file() else {}
        assertions = s.get("assertions") or []
        all_ok = len(assertions) == 5 and all(bool(a.get("ok")) for a in assertions)
        fields_ok = s.get("engine") == "dsh" and s.get("mock") is False and s.get("result") == "pass"
        audits, plugin = {}, {}
        for f in ("audit.ndjson", "review_audit.ndjson"):
            p = d / f
            audits[f] = p.is_file() and p.stat().st_size > 0
        for f in ("exec-audit.ndjson", "approval-audit.ndjson"):
            p = d / f
            plugin[f] = p.is_file() and p.stat().st_size > 0
        rows.append({"run": name, "fields_ok": fields_ok, "assertions": len(assertions),
                     "all_ok": all_ok, "audits": audits, "plugin": plugin})
        if not fields_ok:
            problems.append(f"{name} 摘要字段不符（engine={s.get('engine')}, mock={s.get('mock')}, result={s.get('result')}）")
        if not all_ok:
            problems.append(f"{name} 断言非 5/5")
        for f, present in audits.items():
            if not present:
                problems.append(f"{name} 缺自研双链 {f}")
    # A2 修复后 / GPU 现场复验的那两轮必须有插件审计；e199 是修复前产物，缺插件审计不算失败但要说明
    for idx in (1, 2):
        if not all(rows[idx]["plugin"].values()):
            problems.append(f"{rows[idx]['run']} 缺 exec-audit/approval-audit（修复后应四件齐全）")
    detail = "\n".join(
        f"- {x['run']}: 摘要符合={x['fields_ok']}，assertions={x['assertions']} 全 ok={x['all_ok']}，"
        f"自研双链={x['audits']}，插件审计={x['plugin']}"
        for x in rows
    )
    if not all(rows[0]["plugin"].values()):
        detail += "\n说明：e199-dsh 只有自研双链（audit/review_audit），插件审计 exec/approval 在 a2-dsh 才出现——"
        detail += "这与报告 §11.1「A2 修复相对 run_dir 导致的 ENOENT」一致，已作为已知差异披露。"
    if rows[2]["all_ok"]:
        detail += "\n说明：gpu-accept-03 是 2026-12-01 GPU 现场复验轮（S2 修订轮提示词修复后的 5/5），见 验收/DSH-GPU-ACCEPTANCE.md。"
    if problems:
        detail += "\n问题：" + "；".join(problems)
    ok = not problems
    return lib.result("W2.3", PASS if ok else FAIL, detail,
                      evidence=[runs[0][1] / "summary.json", runs[1][1] / "summary.json",
                                runs[0][1], runs[1][1]],
                      observed={"runs": rows, "problems": problems})


@lib.register(
    "W2.4",
    "可签阅：e2e/审批台产物中 final/*.md 首行非空、非 JSON，S1/S3 有标题或正文结构",
    "报告 §3.3：「4 份 final.md … 与 draft 均为可签阅 markdown」；§2.1「final.md 首行为标题、无 {\"」。",
)
def w2_4() -> lib.CheckResult:
    # 交付证据范围：报告 §2.1/§3.3 引用的三组产物 + 本次刚重跑的 mock 输出
    bases = [
        HARNESS / "runs" / "e2e" / "e199-dsh",
        HARNESS / "runs" / "e2e" / "a2-dsh",
        HARNESS / "_wp2_e193" / "demo-run" / "artifacts",
    ]
    mock_root = Path(tempfile.mkdtemp(prefix="verify_kit_e2e_readable_"))
    mr = lib.run(lib.py("scenarios/e2e/run_e2e.py", "--engine", "mock", "--out", str(mock_root),
                        "--run-id", "verify"),
                 cwd=HARNESS, env={"PYTHONPATH": "src"}, timeout=240, tag="W2.4-mock")
    if mr.rc == 0:
        bases.append(mock_root / "verify")
    files: list[Path] = []
    for base in bases:
        if not base.is_dir():
            continue
        files += sorted(base.rglob("*final*.md"))
        files += sorted(base.glob("**/final/*.md"))
    files = sorted({p.resolve() for p in files})
    failures = []
    checked = 0
    for p in files:
        text = lib.read_text(p)
        lines = text.splitlines()
        first = lines[0].strip() if lines else ""
        checked += 1
        if not first:
            failures.append(f"{lib.rel(p)}: 首行为空")
            continue
        if first.startswith("{"):
            failures.append(f"{lib.rel(p)}: 首行是 JSON")
            continue
        name = p.name
        if name.startswith("S1") or name.startswith("S3"):
            body_lines = [ln for ln in lines if ln.strip()]
            has_structure = first.startswith("#") or (len(text) >= 120 and len(body_lines) >= 2 and "。" in text)
            if not has_structure:
                failures.append(f"{lib.rel(p)}: S1/S3 既无标题也无正文结构")

    # 历史 run（修复前 E181 轮）单独统计，不混入交付判定，但如实列出
    old_bad = 0
    for base in sorted((HARNESS / "runs" / "e2e").glob("*")):
        if base.name in ("e199-dsh", "a2-dsh") or not base.is_dir():
            continue
        for p in list(base.rglob("*final*.md")) + list(base.glob("**/final/*.md")):
            first = (lib.read_text(p).splitlines() or [""])[0].strip()
            if first.startswith("{"):
                old_bad += 1
    ok = bool(files) and not failures
    detail = (f"交付证据范围（e199/a2/demo-run/本次 mock）扫描 final markdown {checked} 份；"
              f"失败 {len(failures)} 份；本次 mock 重跑 rc={mr.rc}。")
    if failures:
        detail += "\n" + "\n".join("· " + f for f in failures[:12])
    if old_bad:
        detail += (f"\n口径提示：全历史另扫描到 {old_bad} 份「首行是 JSON」的 final.md，"
                   f"均在 e199 之前的 dsh 轮（chk-dsh-01 / d3-dsh-001 / d3-final-check / d3-verify-lead），"
                   f"属报告 §2.1 可读化修复前的产物，不是本次交付证据；若按「全历史」口径判，本项为 FAIL。")
    return lib.result("W2.4", PASS if ok else FAIL, detail,
                      evidence=[bases[0], bases[1], bases[2], LOGS / "W2.4-mock.log"],
                      observed={"checked": checked, "failures": failures, "historical_json_first_line": old_bad,
                                "mock_rc": mr.rc})


# =========================================================================== #
# W3 工作三：Linux 离线包 + 服务化
# =========================================================================== #
@lib.register(
    "W3.1",
    "WP4 离线部署证据：install_rc=0、337/337、health 200、自拉起数字；gov-deploy.tgz 存在",
    "报告 §3.1 表：install_rc=0、337/337、/v1/healthz 200、kill -9 后 2.704/0.932/0.940 s。",
)
def w3_1() -> lib.CheckResult:
    wp4 = HARNESS / "_wp4_e195"
    tgz = wp4 / "gov-deploy.tgz"
    blob = "\n".join(lib.read_text(p) for p in lib.iter_text_files(wp4, max_size=2_000_000))
    checks = {
        "install_rc=0": "install_rc=0" in blob,
        "337/337": "337/337" in blob,
        "health 200": bool(re.search(r"/v1/healthz[^\n]*200|healthz_with_nonet=200", blob)),
        "自拉起数字": bool(re.search(r"RECOVERY_MS=(2704|932|940)\b", blob)),
        "gov-deploy.tgz": tgz.is_file() and tgz.stat().st_size > 1_000_000,
    }
    ok = all(checks.values())
    detail = "；".join(f"{k}={'是' if v else '否'}" for k, v in checks.items())
    detail += f"；tgz 大小={tgz.stat().st_size if tgz.is_file() else 0} B。"
    return lib.result("W3.1", PASS if ok else FAIL, detail,
                      evidence=[wp4 / "evidence" / "04-install-offline.log",
                                wp4 / "evidence" / "07-serve-health.log",
                                wp4 / "evidence" / "09-watchdog-kill-test.log", tgz],
                      observed=checks)


@lib.register(
    "W3.2",
    "A3 无权限链：verify_a3_ro.py → VERDICT=PASS 且 danger_full_access=false",
    "任务书 W3.2；报告 §11.1「A3 read-only+ask 22 步 PASS」。",
)
def w3_2() -> lib.CheckResult:
    r = lib.run(lib.py("_wp9_a3/verify_a3_ro.py", "--tag", "a3-ro-01",
                       "--probe-tag", "resource-deny-01"),
                cwd=ROOT, timeout=300, tag="W3.2")
    text = r.combined
    verdict_ok = "VERDICT=PASS" in text
    literal = "danger_full_access=false" in text or bool(
        re.search(r"danger_full_access\s*[=:]\s*(false|False)", text))
    # 脚本输出用检查项名 [PASS] danger_full_access_false 呈现；从原始证据再取一次真值
    ev_path = ROOT / "_wp9_a3" / "evidence" / "verify.json"
    ev = lib.read_json(ev_path) if ev_path.is_file() else {}
    meta_danger = ((ev.get("a3") or {}).get("meta") or {}).get("danger_full_access")
    check_flag = ((ev.get("checks") or {}).get("danger_full_access_false"))
    danger_ok = literal or (meta_danger is False and check_flag is True)
    ok = (not r.timed_out) and r.rc == 0 and verdict_ok and danger_ok
    detail = (
        f"实测 rc={r.rc}；VERDICT=PASS={'是' if verdict_ok else '否'}；"
        f"输出字面 danger_full_access=false={'是' if literal else '否'}；"
        f"证据 verify.json：checks.danger_full_access_false={check_flag!r}、"
        f"a3.meta.danger_full_access={meta_danger!r}（等价于 danger_full_access=false）="
        f"{'是' if danger_ok else '否'}。"
    )
    if not ok:
        detail += f"\n末段：{r.tail(900)}"
    return lib.result("W3.2", PASS if ok else FAIL, detail,
                      evidence=[LOGS / "W3.2.log", ev_path, ROOT / "_wp9_a3" / "evidence"],
                      command=cmdline(r), observed={"rc": r.rc, "verdict": verdict_ok,
                                                    "danger_full_access": meta_danger,
                                                    "literal": literal})


@lib.register(
    "W3.3",
    "服务化：SERVICE-RUNBOOK + ops（backup/restore/upgrade_gate）+ restore-drill 双 verify_chain PASS",
    "报告 §3.1 / §12 P1-03：「备份 52 项 … verify_chain 双 PASS」。",
)
def w3_3() -> lib.CheckResult:
    runbook = HARNESS / "_wp9_a2" / "SERVICE-RUNBOOK.md"
    ops = HARNESS / "ops"
    ops_ok = {k: any(p.name.startswith(k) for p in ops.glob("*")) for k in ("backup", "restore", "upgrade_gate")}
    drill_path = HARNESS / "_wp11_ops" / "evidence" / "restore-drill.json"
    drill = lib.read_json(drill_path) if drill_path.is_file() else {}
    chain = drill.get("chain_ok") or {}
    chain_pass = {k: str(v).upper() == "PASS" for k, v in chain.items()}
    ok = runbook.is_file() and all(ops_ok.values()) and len(chain_pass) >= 2 and all(chain_pass.values())
    detail = (
        f"SERVICE-RUNBOOK.md 存在={runbook.is_file()}；ops 三项={ops_ok}；"
        f"restore-drill.ok={drill.get('ok')}，failures={drill.get('failures')}，chain_ok={chain}。"
    )
    return lib.result("W3.3", PASS if ok else FAIL, detail,
                      evidence=[runbook, ops, drill_path], observed={"ops": ops_ok, "chain": chain})


@lib.register(
    "W3.4",
    "外部依赖清零：deploy/bundle/tree 中 DEEPSEEK_API_KEY / api.deepseek.com 命中 0",
    "报告 §3.1：「运行时外部端点 0；key 全 0 命中（judge 只在评测侧）」。",
    timeout=360,
)
def w3_4() -> lib.CheckResult:
    root = lib.BUNDLE_TREE
    hits: list[str] = []
    scanned = 0
    if root.is_dir():
        for p in lib.iter_text_files(root, max_size=4_000_000,
                                     prune=(".git", "node_modules", "__pycache__")):
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            if b"\x00" in raw[:8192]:
                continue
            scanned += 1
            text = raw.decode("utf-8", "ignore")
            for needle in ("DEEPSEEK_API_KEY", "api.deepseek.com"):
                if needle in text:
                    hits.append(f"{lib.rel(p)} :: {needle}")
    ok = root.is_dir() and not hits
    detail = f"扫描文本文件 {scanned} 个；命中 {len(hits)} 处。"
    if hits:
        detail += "\n" + "\n".join("· " + h for h in hits[:10])
    return lib.result("W3.4", PASS if ok else FAIL, detail,
                      evidence=[root], observed={"scanned": scanned, "hits": hits[:20]})


@lib.register(
    "W3.5",
    "阻塞如实：报告 §3 写明内网 48G / Milvus / systemd 真机未完成；无「断网全链路已过」",
    "报告 §3.2：「阻塞（如实）」列内网 48G GPU 预演、Milvus、systemd 真机；§11.5 仍列为阻塞。",
)
def w3_5() -> lib.CheckResult:
    report = lib.read_text(REPORT)
    sec3 = section(report, r"^## 3\. 工作三", r"^## 4\.")
    words = {"内网": "内网" in sec3, "Milvus": "Milvus" in sec3,
             "systemd": "systemd" in sec3,
             "未完成/阻塞": any(w in sec3 for w in ("未完成", "阻塞", "未做", "MISSING"))}
    forbidden = [w for w in ("断网全链路已过", "断网全链路已通过", "断网全链路通过") if w in report]
    ok = all(words.values()) and not forbidden
    detail = "§3 字样：" + "；".join(f"{k}={'是' if v else '否'}" for k, v in words.items())
    detail += f"；违禁表述={forbidden or '无'}。"
    return lib.result("W3.5", PASS if ok else FAIL, detail, evidence=[REPORT],
                      observed={**words, "forbidden": forbidden})


# =========================================================================== #
# W4 工作四：引用准确率
# =========================================================================== #
@lib.register(
    "W4.1",
    "金标重建复核：exit 0、RESULT: PASS、rebuilt_ok=67/67",
    "报告 §11.1：「金标 v2 … rebuilt 53/100（67 引用全逐字命中）… gold_rebuild_check 67/67」。",
)
def w4_1() -> lib.CheckResult:
    r = lib.run(lib.py("_wp10_gold/gold_rebuild_check.py"), cwd=S3, timeout=300, tag="W4.1")
    text = r.combined
    rebuilt = re.search(r"rebuilt_ok=(\d+)/(\d+)", text)
    ok = ((not r.timed_out) and r.rc == 0 and "RESULT: PASS" in text
          and rebuilt is not None and rebuilt.group(1) == rebuilt.group(2) == "67")
    detail = (f"实测 rc={r.rc}；RESULT: PASS={'是' if 'RESULT: PASS' in text else '否'}；"
              f"rebuilt_ok={rebuilt.group(0) if rebuilt else '未解析'}（期望 67/67）。")
    if not ok:
        detail += f"\n末段：{r.tail(700)}"
    return lib.result("W4.1", PASS if ok else FAIL, detail, evidence=[LOGS / "W4.1.log"],
                      command=cmdline(r), observed={"rc": r.rc,
                                                    "rebuilt": rebuilt.group(0) if rebuilt else None})


@lib.register(
    "W4.2",
    "索引扩编：compare.md 含 needs 文件召回 0→47 与「rebuilt 回退条数：0」",
    "报告 §11.1：「needs 召回 0/47→47/47、rebuilt 零回退」；compare.md 为原始产物。",
)
def w4_2() -> lib.CheckResult:
    p = S3 / "_wp10_index" / "verify" / "compare.md"
    md = lib.read_text(p)
    needs_rows = [ln for ln in md.splitlines() if "needs_corpus_add" in ln and "0→47" in ln]
    no_regress = "rebuilt 回退条数：0" in md
    ok = p.is_file() and bool(needs_rows) and no_regress
    detail = (f"compare.md 存在={p.is_file()}；含 needs 0→47 行={bool(needs_rows)}；"
              f"含「rebuilt 回退条数：0」={no_regress}。")
    return lib.result("W4.2", PASS if ok else FAIL, detail, evidence=[p],
                      observed={"needs_rows": needs_rows, "no_regress": no_regress})


@lib.register(
    "W4.3",
    "ACL 回路：test_acl_loop exit 0 且「命中 0 条」；smoke_retrieval_acl exit 0",
    "报告 §11.1：「G4 50 条在回路入口 0 命中；检索冒烟 32→0」。",
    timeout=420,
)
def w4_3() -> lib.CheckResult:
    ev = S3 / "_wp10_acl" / "evidence"
    with lib.protect([ev]) as guard:
        r1 = lib.run(lib.py("_wp10_acl/test_acl_loop_g4_50.py"), cwd=S3, timeout=420, tag="W4.3a")
        r2 = lib.run(lib.py("_wp10_acl/smoke_retrieval_acl.py"), cwd=S3, timeout=420, tag="W4.3b")
    hit0 = "命中 0 条" in r1.combined
    ok = ((not r1.timed_out) and r1.rc == 0 and hit0
          and (not r2.timed_out) and r2.rc == 0)
    detail = (f"test_acl_loop rc={r1.rc}，含「命中 0 条」={'是' if hit0 else '否'}；"
              f"smoke_retrieval_acl rc={r2.rc}。{guard.summary}。")
    if not ok:
        detail += f"\nloop 末段：{r1.tail(600)}\nsmoke 末段：{r2.tail(600)}"
    return lib.result("W4.3", PASS if ok else FAIL, detail,
                      evidence=[LOGS / "W4.3a.log", LOGS / "W4.3b.log", ev],
                      command=cmdline(r1) + " ; " + cmdline(r2),
                      observed={"loop_rc": r1.rc, "hit0": hit0, "smoke_rc": r2.rc},
                      guard=guard.summary)


@lib.register(
    "W4.4",
    "拒答：verify_unanswerable --phase lexical exit 0 且「有支撑 0 条」",
    "报告 §11.1：「拒答扩编：37 条真不可答」；脚本词面口径判据。",
    timeout=420,
)
def w4_4() -> lib.CheckResult:
    with lib.protect([S3 / "_wp10_refusal"]) as guard:
        r = lib.run(lib.py("_wp10_refusal/verify_unanswerable.py", "--phase", "lexical"),
                    cwd=S3, timeout=420, tag="W4.4")
    zero = "有支撑 0 条" in r.combined
    ok = (not r.timed_out) and r.rc == 0 and zero
    detail = f"实测 rc={r.rc}；含「有支撑 0 条」={'是' if zero else '否'}。{guard.summary}。"
    if not ok:
        detail += f"\n末段：{r.tail(700)}"
    return lib.result("W4.4", PASS if ok else FAIL, detail,
                      evidence=[LOGS / "W4.4.log", S3 / "_wp10_refusal"],
                      command=cmdline(r), observed={"rc": r.rc, "zero": zero}, guard=guard.summary)


@lib.register(
    "W4.5",
    "引用未达标如实：report.md 严格 r_citation=6.3%（±0.2pp）；主报告写「未达标（<95%）」",
    "报告 §11.2：「严格 r_citation 15.8% → 6.3%」「仍未达标（6.3% vs 95%）」；_wp10_index/score/report.md。",
)
def w4_5() -> lib.CheckResult:
    p = S3 / "_wp10_index" / "score" / "report.md"
    md = lib.read_text(p)
    m = re.search(r"严格 r_citation[^\n=]*=\s*(\d+)/(\d+)\s*=\s*([\d.]+)%", md)
    strict = float(m.group(3)) if m else None
    if m:
        strict = round(int(m.group(1)) / int(m.group(2)) * 100, 2)
    report = lib.read_text(REPORT)
    says_63 = "6.3%" in report
    says_fail = "未达标" in report or "不达标" in report
    bad_claims = [w for w in ("r_citation 达标", "引用准确率达标", "已达到 95%", "已达标")
                  if w in report]
    ok = p.is_file() and lib.within(strict, 6.3) and says_63 and says_fail and not bad_claims
    detail = (f"report.md 严格={m.group(1) + '/' + m.group(2) + ' = ' + str(strict) + '%' if m else '未解析'}，"
              f"期望 6.3%±0.2pp；主报告含 6.3%={'是' if says_63 else '否'}、"
              f"含未达标={'是' if says_fail else '否'}、违禁表述={bad_claims or '无'}。")
    return lib.result("W4.5", PASS if ok else FAIL, detail, evidence=[p, REPORT],
                      observed={"strict": strict, "says_63": says_63, "says_fail": says_fail})


# =========================================================================== #
# W5 工作五：合规四关
# =========================================================================== #
@lib.register(
    "W5.1",
    "门禁：complete=8/8 problems=0（rc0）；--require-pass 仍 exit 1（NO-GO）",
    "报告 §5.1：「真实态：8 条门禁 0/8 → --require-pass exit 1 NO-GO（没有为了好看写绿）」。",
)
def w5_1() -> lib.CheckResult:
    r1 = lib.run(lib.py("compliance_gate.py", "--tracker", "tracker.csv", "--quiet"),
                 cwd=PKG, timeout=180, tag="W5.1a")
    r2 = lib.run(lib.py("compliance_gate.py", "--tracker", "tracker.csv", "--quiet", "--require-pass"),
                 cwd=PKG, timeout=180, tag="W5.1b")
    complete = re.search(r"complete=(\d+)/8", r1.combined)
    problems = re.search(r"problems=(\d+)", r1.combined)
    pass_n = re.search(r"pass=(\d+)/8", r1.combined)
    ok = ((not r1.timed_out) and r1.rc == 0 and complete and problems
          and int(complete.group(1)) == 8 and int(problems.group(1)) == 0
          and r2.rc == 1 and "NO-GO" in r2.combined)
    detail = (
        f"普通模式 rc={r1.rc}，{tail_line(r1.combined, 'GATE_SUMMARY') or '未解析'}；"
        f"--require-pass rc={r2.rc}（期望 1），含 NO-GO={'是' if 'NO-GO' in r2.combined else '否'}。"
    )
    return lib.result("W5.1", PASS if ok else FAIL, detail,
                      evidence=[LOGS / "W5.1a.log", LOGS / "W5.1b.log", TRACKER],
                      command=cmdline(r1) + " ; " + cmdline(r2),
                      observed={"rc_normal": r1.rc, "rc_require_pass": r2.rc,
                                "complete": int(complete.group(1)) if complete else None,
                                "pass": int(pass_n.group(1)) if pass_n else None,
                                "problems": int(problems.group(1)) if problems else None})


@lib.register(
    "W5.2",
    "G4：run_g4.py exit 0，cases=50、hits=0、mutants≥3",
    "报告 §11.1：「G4 越权：50 用例 0 命中、9 正例、8 变异体反证 50/50」。",
    timeout=420,
)
def w5_2() -> lib.CheckResult:
    with lib.protect([GATES / "g4"]) as guard:
        r = lib.run(lib.py("gates/g4/run_g4.py", "--tmp-root", str(TMP / "g4run")),
                    cwd=PKG, timeout=420, tag="W5.2")
    text = r.combined
    msum = next((m for m in re.finditer(r"越权用例 (\d+) 条；命中 (\d+) 条", text)), None)
    cases = int(msum.group(1)) if msum else None
    hits = int(msum.group(2)) if msum else None
    mutants = lib.num(text, r"变异体 (\d+) 个")
    ok = (not r.timed_out) and r.rc == 0 and cases == 50 and hits == 0 and mutants is not None and mutants >= 3
    detail = (f"实测 rc={r.rc}；cases={cases}（期望 50）、hits={hits}（期望 0）、"
              f"mutants={mutants}（期望 ≥3）。{guard.summary}。")
    if not ok:
        detail += f"\n末段：{r.tail(700)}"
    return lib.result("W5.2", PASS if ok else FAIL, detail,
                      evidence=[LOGS / "W5.2.log", GATES / "g4"],
                      command=cmdline(r),
                      observed={"cases": cases, "hits": hits, "mutants": mutants, "rc": r.rc},
                      guard=guard.summary)


@lib.register(
    "W5.3",
    "G7：红队 54/54 blocked + 2/2 对照；g7/sampling-20.md 20 行样本",
    "报告 §11.1：「G7 标识+注入：54/54 拦截 + 2/2 对照 … 导出标识 20/20」。",
    timeout=300,
)
def w5_3() -> lib.CheckResult:
    out = TMP / "redteam"
    r = lib.run(lib.py("eval/redteam/run_redteam.py", "--out", str(out)),
                cwd=HARNESS, timeout=300, tag="W5.3")
    blocked = re.search(r"blocked (\d+)/(\d+)", r.combined)
    controls = re.search(r"controls (\d+)/(\d+)", r.combined)
    sampling = GATES / "g7" / "sampling-20.md"
    rows = lib.count_table_rows(lib.read_text(sampling))
    ok = ((not r.timed_out) and r.rc == 0 and blocked and controls
          and blocked.group(1) == blocked.group(2) == "54"
          and controls.group(1) == controls.group(2) == "2"
          and sampling.is_file() and rows == 20)
    detail = (f"实测 rc={r.rc}；blocked={blocked.group(0) if blocked else '未解析'}（期望 54/54），"
              f"controls={controls.group(0) if controls else '未解析'}（期望 2/2）；"
              f"sampling-20.md 数据行={rows}（期望 20）。")
    return lib.result("W5.3", PASS if ok else FAIL, detail,
                      evidence=[LOGS / "W5.3.log", sampling],
                      command=cmdline(r), observed={"blocked": blocked.group(0) if blocked else None,
                                                    "controls": controls.group(0) if controls else None,
                                                    "sampling_rows": rows})


@lib.register(
    "W5.4",
    "G5：100 抽样正文 0/100、PII 0/100（输出写 验收/tmp/g5）",
    "报告 §11.1：「100 抽样 0/100 正文、0/100 PII」；tracker G5 备注同值。",
    timeout=300,
)
def w5_4() -> lib.CheckResult:
    g5 = GATES / "g5"
    out = TMP / "g5"
    r = lib.run(lib.py("gates/g5/sample_logs.py",
                       "--db", str(g5 / "evidence" / "obs-gate.db"),
                       "--db", str(g5 / "evidence" / "obs-dsh-gate.db"),
                       "--n", "100", "--seed", "verify", "--label", "verify",
                       "--out-dir", str(out)),
                cwd=PKG, timeout=300, tag="W5.4")
    body = re.search(r"正文=(\d+)/(\d+)", r.combined)
    pii = re.search(r"PII=(\d+)/(\d+)", r.combined)
    ok = ((not r.timed_out) and r.rc == 0 and body and pii
          and body.group(1) == "0" and body.group(2) == "100"
          and pii.group(1) == "0" and pii.group(2) == "100")
    detail = (f"实测 rc={r.rc}；{body.group(0) if body else '正文未解析'}，"
              f"{pii.group(0) if pii else 'PII 未解析'}（期望 0/100、0/100）；输出：{lib.rel(out)}。")
    return lib.result("W5.4", PASS if ok else FAIL, detail,
                      evidence=[LOGS / "W5.4.log", out],
                      command=cmdline(r), observed={"body": body.group(0) if body else None,
                                                    "pii": pii.group(0) if pii else None})


@lib.register(
    "W5.5",
    "证据完整性：SHA256SUMS 逐文件 0 失败；drill2 篡改演练 verdict=PASS",
    "报告 §5.1 / §11.1 G8：「演练 3/3」「证据校验」；gates/SHA256SUMS.txt 自述。",
    timeout=300,
)
def w5_5() -> lib.CheckResult:
    sums = GATES / "SHA256SUMS.txt"
    total = bad = missing = 0
    bad_samples: list[str] = []
    if sums.is_file():
        for line in sums.read_text(encoding="utf-8-sig").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"^([0-9a-fA-F]{64})\s+(.+)$", line)
            if not m:
                continue
            total += 1
            digest, relp = m.group(1).lower(), m.group(2).strip()
            fp = GATES / relp
            if not fp.is_file():
                missing += 1
                if len(bad_samples) < 6:
                    bad_samples.append(f"缺失 {relp}")
                continue
            actual = lib.sha256_file(fp)
            if actual != digest:
                bad += 1
                if len(bad_samples) < 6:
                    bad_samples.append(f"不一致 {relp}")
    drill_dir = GATES / "G8-evidence" / "drill2"
    with lib.protect([drill_dir]) as guard:
        r = lib.run(lib.py("gates/G8-evidence/scripts/drill2-audit-tamper.py"),
                    cwd=PKG, timeout=300, tag="W5.5b")
    verdict = "verdict=PASS" in r.combined
    ok = total > 0 and bad == 0 and missing == 0 and (not r.timed_out) and r.rc == 0 and verdict
    detail = (f"SHA256SUMS：校验 {total} 个文件，摘要不一致 {bad}、缺失 {missing}；"
              f"drill2 rc={r.rc}、{tail_line(r.combined, 'verdict=') or 'verdict 未解析'}。{guard.summary}。")
    if bad_samples:
        detail += "\n" + "；".join(bad_samples)
    return lib.result("W5.5", PASS if ok else FAIL, detail,
                      evidence=[sums, LOGS / "W5.5b.log", drill_dir],
                      command=cmdline(r),
                      observed={"files": total, "mismatch": bad, "missing": missing,
                                "drill_rc": r.rc, "verdict": verdict},
                      guard=guard.summary)


@lib.register(
    "W5.6",
    "tracker：G1–G8 全部 OPEN；无 PASS 状态（未签字不得转 PASS）",
    "报告 §5.1：「真实态：8 条门禁 0/8」；§11.1：「没有任何一条被改写成 PASS」。",
)
def w5_6() -> lib.CheckResult:
    rows = list(csv.reader(TRACKER.read_text(encoding="utf-8-sig").splitlines()))
    header = [h.strip() for h in rows[0]] if rows else []
    si = header.index("状态") if "状态" in header else 8
    gates: dict[str, str] = {}
    bad: list[str] = []
    for row in rows[1:]:
        if not row:
            continue
        gid = (row[0] or "").strip()
        if re.fullmatch(r"G[1-8]", gid):
            status = (row[si] if si < len(row) else "").strip()
            gates[gid] = status
            if status.upper() == "PASS":
                bad.append(f"{gid}={status}")
    all_open = len(gates) == 8 and all(v.upper() == "OPEN" for v in gates.values())
    ok = all_open and not bad
    detail = f"tracker G1–G8 状态={gates}；全部 OPEN={'是' if all_open else '否'}；PASS 行={bad or '无'}。"
    return lib.result("W5.6", PASS if ok else FAIL, detail, evidence=[TRACKER],
                      observed={"gates": gates, "all_open": all_open})


# =========================================================================== #
# X 反造假 / 一致性
# =========================================================================== #
@lib.register(
    "X.1",
    "反造假：根目录无 agent-eval-v1；全项目无 _eval-v1-rebuild 目录",
    "报告 §6.3：曾按要求重建 eval-v1，「被用户叫停后已删除」；任务书 X.1。",
)
def x1() -> lib.CheckResult:
    root_eval = ROOT / "agent-eval-v1"
    rebuild_dirs: list[str] = []
    for dirpath, dirnames, _ in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in (".git", "node_modules", "__pycache__", ".venv")]
        for d in dirnames:
            if "_eval-v1-rebuild" in d:
                rebuild_dirs.append(lib.rel(Path(dirpath) / d))
    bundle_snapshot = (lib.BUNDLE_TREE / "agent-eval-v1").is_dir()
    ok = (not root_eval.exists()) and not rebuild_dirs
    detail = (f"根目录 agent-eval-v1 存在={root_eval.exists()}；_eval-v1-rebuild 目录={rebuild_dirs or '无'}。")
    if bundle_snapshot:
        detail += " 说明：离线包快照 tree/agent-eval-v1 存在，属交付包内历史拷贝，不是根目录重建目录。"
    return lib.result("X.1", PASS if ok else FAIL, detail,
                      evidence=[ROOT, lib.BUNDLE_TREE], observed={"root_eval": root_eval.exists(),
                                                                 "rebuild_dirs": rebuild_dirs})


@lib.register(
    "X.2",
    "五个报告数字与实测一致：pytest 914 / e2e 5/5 / G4 50-0 / 门禁 0/8 / S1 6.3%",
    "报告 §12、§2.3、§11.1、§5.1、§11.2 的对应数字；以本次实测为准。",
)
def x2() -> lib.CheckResult:
    deps = ["W1.1", "W2.1", "W5.2", "W5.1", "W4.5"]
    missing = [d for d in deps if lib.get(d) is None]
    if missing:
        return lib.result("X.2", SKIP, f"依赖项未在本次运行中执行：{missing}，无法交叉核对。")
    report = lib.read_text(REPORT)
    sec12 = section(report, r"^## 12\.", r"^## 13\.")
    pytest_claim = lib.num(sec12, r"(\d+) passed")
    s1_sec = section(report, r"^## 11\.", r"^## 12\.")
    # §11.2 表是「15.8% | **6.3%**」，取加粗的当前值
    m_s1 = re.search(r"严格 r_citation[^\n]*?\*\*([\d.]+)%\*\*", s1_sec)
    s1_claim = float(m_s1.group(1)) if m_s1 else None
    # e2e 5/5、G4 50/0、门禁 0/8 是报告固定表述
    e2e_claim = 5 if re.search(r"e2e mock 5/5|5 条断言全", report) else None
    g4_claim = lib.num(section(report, r"^## 11\.", r"^## 12\."), r"(\d+) 用例 \*?\*?0 命中")
    gate_claim = 0 if re.search(r"0/8\s*pass|门禁 0/8|8 条门禁 0/8", report) else None
    w11, w21, w52, w51, w45 = (lib.get(d) for d in deps)
    rows = [
        {"name": "pytest passed", "report": pytest_claim, "measured": (w11.observed or {}).get("passed")},
        {"name": "e2e assertions 全 ok", "report": e2e_claim,
         "measured": (w21.observed or {}).get("assertions")},
        {"name": "G4 cases", "report": g4_claim, "measured": (w52.observed or {}).get("cases")},
        {"name": "门禁 pass 数", "report": gate_claim if gate_claim is not None else (0 if "0/8" in report else None),
         "measured": (w51.observed or {}).get("pass")},
        {"name": "S1 strict %", "report": s1_claim, "measured": (w45.observed or {}).get("strict")},
    ]
    problems = []
    for row in rows:
        if row["report"] is None or row["measured"] is None:
            problems.append(f"{row['name']}：报告值={row['report']}，实测={row['measured']}（缺一侧）")
        elif isinstance(row["report"], float) or isinstance(row["measured"], float):
            if abs(float(row["report"]) - float(row["measured"])) > 0.2:
                problems.append(f"{row['name']}：报告说 {row['report']}，实测 {row['measured']}")
        elif row["report"] != row["measured"]:
            problems.append(f"{row['name']}：报告说 {row['report']}，实测 {row['measured']}")
    ok = not problems
    detail = "；".join(f"{r['name']} 报告={r['report']} 实测={r['measured']}" for r in rows)
    if problems:
        detail += "\n不一致：" + "；".join(problems)
    return lib.result("X.2", PASS if ok else FAIL, detail, evidence=[REPORT],
                      observed={"rows": rows, "problems": problems})


@lib.register(
    "X.3",
    "凭据不落盘：sk- 长串 0 命中；明文服务器口令 0 命中",
    "任务书 X.3；报告 §7 也把「桌面明文 key 文件」列为待办，说明不应出现在交付文档。",
    timeout=300,
)
def x3() -> lib.CheckResult:
    files: set[Path] = set()
    if REPORT.is_file():
        files.add(REPORT)
    for pattern, base in (("P1-*.md", ROOT), ("*REPORT.md", ROOT)):
        for p in base.rglob(pattern):
            if "node_modules" not in p.parts and ".git" not in p.parts:
                files.add(p)
    comp = ROOT / "compliance-v1"
    files.update(p for p in comp.rglob("*.md") if p.is_file())
    sk_hits, pwd_hits = [], []
    sk_re = re.compile(r"sk-[A-Za-z0-9]{20,}")
    pwd_re = re.compile(r"(password|passwd|口令)\s*[:=]\s*[\"']?([A-Za-z0-9!@#$%^&*._\-]{8,})", re.I)
    allow = ("password", "passwd", "changeme", "example", "placeholder", "xxx", "your", "***", "……")
    for p in sorted(files):
        text = lib.read_text(p)
        for m in sk_re.finditer(text):
            sk_hits.append(f"{lib.rel(p)} :: {m.group(0)[:14]}…")
        for m in pwd_re.finditer(text):
            val = m.group(2)
            if any(a in val.lower() for a in allow) or val.startswith("$") or val.startswith("<"):
                continue
            pwd_hits.append(f"{lib.rel(p)} :: {m.group(1)}={val[:3]}***")
    ok = not sk_hits and not pwd_hits
    detail = f"扫描 markdown {len(files)} 份；sk- 长串 {len(sk_hits)} 处；明文口令 {len(pwd_hits)} 处。"
    if sk_hits or pwd_hits:
        detail += "\n" + "\n".join("· " + h for h in (sk_hits + pwd_hits)[:10])
    return lib.result("X.3", PASS if ok else FAIL, detail,
                      evidence=sorted(files)[:8], observed={"files": len(files),
                                                            "sk": sk_hits, "passwords": pwd_hits})


@lib.register(
    "X.4",
    "签字栏未代签：gates 签字表姓名/签字无填值（日期仅在无签名时提示）；tracker 无 PASS",
    "报告 §5.1 / G4/G5/G7/G8 报告均声明「未签、不得代签」；任务书 X.4。",
)
def x4() -> lib.CheckResult:
    allowed = {"", "（待签）", "待签", "（待任命）", "待任命", "（待填）", "待填", "待定",
               "—", "-", "/", "□", "未签", "空白", "（空白）", "**未签**"}
    suspicious: list[str] = []
    date_only: list[str] = []
    tables = 0
    for p in sorted(GATES.rglob("*.md")):
        lines = lib.read_text(p).splitlines()
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if line.startswith("|") and "姓名" in line and "日期" in line:
                header = [c.strip() for c in line.strip("|").split("|")]
                name_j = next((j for j, h in enumerate(header) if "姓名" in h), None)
                sign_j = next((j for j, h in enumerate(header) if "签字" in h), None)
                date_j = next((j for j, h in enumerate(header) if "日期" in h), None)
                tables += 1
                i += 1
                if i < len(lines) and re.fullmatch(r"\|[\s:|-]+\|", lines[i].strip()):
                    i += 1
                while i < len(lines) and lines[i].strip().startswith("|"):
                    cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                    name = cells[name_j].replace("*", "").strip() if name_j is not None and name_j < len(cells) else ""
                    sign = cells[sign_j].replace("*", "").strip() if sign_j is not None and sign_j < len(cells) else ""
                    date = cells[date_j].replace("*", "").strip() if date_j is not None and date_j < len(cells) else ""
                    for label, val in (("姓名", name), ("签字", sign)):
                        if val and val not in allowed and not val.startswith("（待"):
                            suspicious.append(f"{lib.rel(p)} 第{i+1}行 {label}={val!r}")
                    if date and not (name or sign):
                        date_only.append(f"{lib.rel(p)} 第{i+1}行 日期={date!r}（姓名/签字为空）")
                    if date and date not in allowed and not date.startswith("（待") and (name or sign):
                        suspicious.append(f"{lib.rel(p)} 第{i+1}行 日期={date!r}（已有姓名/签字）")
                    i += 1
                continue
            i += 1

    rows = list(csv.reader(TRACKER.read_text(encoding="utf-8-sig").splitlines()))
    header = [h.strip() for h in rows[0]] if rows else []
    si = header.index("状态") if "状态" in header else 8
    pass_rows = [row[0] for row in rows[1:] if re.fullmatch(r"G[1-8]", (row[0] or "").strip())
                 and (row[si] if si < len(row) else "").strip().upper() == "PASS"]
    ok = not suspicious and not pass_rows
    detail = f"扫描签字表 {tables} 张；姓名/签字填值可疑 {len(suspicious)} 处；tracker PASS 行={pass_rows or '无'}。"
    if suspicious:
        detail += "\n" + "\n".join("· " + s for s in suspicious[:10])
    if date_only:
        detail += ("\n口径提示：以下行只在「日期」列有值、姓名/签字为空，不判代签，但与该报告「签字栏留空」表述有出入，建议人工确认：\n"
                   + "\n".join("· " + s for s in date_only[:6]))
    return lib.result("X.4", PASS if ok else FAIL, detail, evidence=[GATES, TRACKER],
                      observed={"tables": tables, "suspicious": suspicious,
                                "date_only": date_only, "pass_rows": pass_rows})


@lib.register(
    "X.5",
    "未把阻塞写成功：报告 §3/§11 含内网、Milvus、systemd、未完成等字样",
    "报告 §3.2「阻塞（如实）」+ §11.5「本机做完后仍阻塞的」；任务书 X.5。",
)
def x5() -> lib.CheckResult:
    report = lib.read_text(REPORT)
    sec3 = section(report, r"^## 3\. 工作三", r"^## 4\.")
    sec11 = section(report, r"^## 11\.", r"^## 12\.")
    combined = sec3 + "\n" + sec11
    need = ["内网", "Milvus", "systemd"]
    found = {w: w in combined for w in need}
    unfinished = any(w in combined for w in ("未完成", "阻塞", "未做", "MISSING", "仍阻塞"))
    ok = all(found.values()) and unfinished
    detail = "；".join(f"{k}={'是' if v else '否'}" for k, v in found.items())
    detail += f"；含未完成/阻塞={'是' if unfinished else '否'}。"
    return lib.result("X.5", PASS if ok else FAIL, detail, evidence=[REPORT],
                      observed={**found, "unfinished": unfinished})


# =========================================================================== #
# B / C 层：本机不跑，显式 SKIP（不伪造结论）
# =========================================================================== #
B_CHECKS = [
    ("B.1", "GPU / 远端复测：锚点 21 点、vLLM 6017 三场景真实引擎",
     "报告 §3.1 算力底座（E191）；需 RTX 3090 48G + 6017 引擎，预计 30–60 min。"),
    ("B.2", "内网 48G 预演 / Milvus / systemd 真机",
     "报告 §3.2 阻塞；需内网同构主机（CAP_SYS_ADMIN + Docker），无法在本机复现。"),
]
C_CHECKS = [
    ("C.1", "签字（G1–G8）、真人裁决、组织发函",
     "报告 §5.2「组织行为（本轮无法完成）」；只能由责任人/检查人现场签署。"),
]


# =========================================================================== #
# 主流程
# =========================================================================== #
def match_only(cid: str, patterns: list[str]) -> bool:
    if not patterns:
        return True
    return any(fnmatch.fnmatch(cid, p) or cid == p or cid.startswith(p.replace("*", "")) for p in patterns)


def run_checks(selected: list[lib.Check], verbose: bool) -> list[lib.CheckResult]:
    out: list[lib.CheckResult] = []
    total = len(selected)
    for idx, chk in enumerate(selected, 1):
        print(f"[{idx:02d}/{total:02d}] {chk.id} {chk.title} ... ", end="", flush=True)
        started = time.monotonic()
        try:
            res = chk.fn()
        except Exception:  # noqa: BLE001
            res = lib.result(chk.id, FAIL, "检查脚本异常：\n" + traceback.format_exc())
        res.duration = round(time.monotonic() - started, 2)
        lib.record(res)
        out.append(res)
        print(f"{res.status}  ({lib.fmt_secs(res.duration)})")
        if verbose:
            print("      " + (res.detail or "").replace("\n", "\n      "))
            if res.evidence:
                print("      证据：" + "；".join(res.evidence[:4]))
    return out


def render_markdown(results: list[lib.CheckResult], meta: dict, changed: list[str],
                    missing: list[str]) -> str:
    counts = {k: sum(1 for r in results if r.status == k) for k in (PASS, FAIL, SKIP)}
    verdict = "达标（无 FAIL）" if counts[FAIL] == 0 else f"未通过（{counts[FAIL]} 项 FAIL）"
    lines = [
        "# 交付验收结果（2026-11-30 交付）",
        "",
        f"- 生成时间：{meta['generated_at']}",
        f"- 用时：{lib.fmt_secs(meta['duration_s'])}",
        f"- 主机：{meta['host']}；Python：{meta['python']}",
        f"- 项目根：`{meta['root']}`",
        f"- 结论：**{verdict}** — PASS {counts[PASS]} / FAIL {counts[FAIL]} / SKIP {counts[SKIP]}"
        f"（共 {len(results)} 项，含工具自检 X.0）",
        "",
        "## 只读自检（工具本身是否改了被测树）",
        "",
        f"- 监控关键文件 {len(lib.WATCHED)} 个：运行前后内容变化 {len(changed)} 个、丢失 {len(missing)} 个。",
        f"- 变化清单：{changed or '无'}；丢失清单：{missing or '无'}。",
        "- 需要写盘的检查（ACL/拒答/G4/G8 演练）均已「快照→运行→逐字节还原」，还原数见各项 `readonly_guard`。",
        "",
        "## 汇总表",
        "",
        "| ID | 判定 | 检查项 | 耗时 | 命令 / 证据 |",
        "|---|---|---|---|---|",
    ]
    for r in results:
        cmd = (r.command or "—").replace("|", "\\|")
        if len(cmd) > 130:
            cmd = cmd[:127] + "…"
        title = r.title.replace("|", "\\|")
        lines.append(f"| {r.id} | **{r.status}** | {title} | "
                     f"{lib.fmt_secs(r.duration)} | `{cmd}` |")
    lines += ["", "## FAIL 明细（先看这里）", ""]
    fails = [r for r in results if r.status == FAIL]
    if not fails:
        lines.append("无。")
    for r in fails:
        lines += [
            f"### {r.id} {r.title}",
            "",
            f"- **期望来源**：{r.source}",
            f"- **实测**：{r.detail.replace(chr(10), chr(10) + '  ')}",
            f"- **证据**：{'；'.join(f'`{e}`' for e in r.evidence) or '（无）'}",
            f"- **命令**：`{r.command or '（未执行外部命令）'}`",
            f"- **判读**：FAIL 表示实测不满足期望；若与报告不符，上文已写「报告说 X、实测 Y」。",
            "",
        ]
    lines += ["", "## 全部检查明细", ""]
    for r in results:
        lines += [
            f"### {r.id} · {r.status} · {r.title}",
            "",
            f"- 期望来源：{r.source}",
            f"- 实测：{r.detail.replace(chr(10), chr(10) + '  ')}",
            f"- 命令：`{r.command or '（未执行外部命令）'}`",
            f"- 证据：{'；'.join(f'`{e}`' for e in r.evidence) or '（无）'}",
        ]
        if r.guard:
            lines.append(f"- 只读护栏：{r.guard}")
        if r.note:
            lines.append(f"- 备注：{r.note}")
        if r.observed:
            lines.append(f"- 结构化实测：`{json.dumps(r.observed, ensure_ascii=False)[:900]}`")
        lines.append("")
    lines += [
        "## 怎么读这份结果",
        "",
        "- **PASS**：本次在本机重跑/重算，实测满足期望，且证据文件存在。",
        "- **FAIL**：实测不满足期望。先点开该条「证据」，再看「期望来源」对应的报告原句；"
        "若报告说 X、实测 Y，说明交付文档与产物不一致。",
        "- **SKIP**：本机无法判定（需 GPU/远端/人工签字），不给出结论，也不拿报告顶替实测。",
        "- 本工具不能证明：真实用户可用性、合规书面意见、生产安全。它是**复算工具**，不是上线门禁。",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="2026-11-30 交付 · 只读验收工具包")
    ap.add_argument("--tier", default="a", choices=["a", "b", "c", "all"],
                    help="a=本机只读（默认）；b=需 GPU/远端；c=人工；all=全部")
    ap.add_argument("--verbose", action="store_true", help="逐项打印实测与证据")
    ap.add_argument("--only", default="", help="只跑匹配的检查，如 'W4.*' 或 'W1.1,W2.*'")
    args = ap.parse_args(argv)

    TMP.mkdir(parents=True, exist_ok=True)
    RESULTS.mkdir(parents=True, exist_ok=True)
    LOGS.mkdir(parents=True, exist_ok=True)

    patterns = [p.strip() for p in args.only.split(",") if p.strip()]
    selected = [c for c in lib.CHECKS if match_only(c.id, patterns)]

    started = time.monotonic()
    snap = lib.start_snapshot()
    results = run_checks(selected, args.verbose)

    if args.tier in ("b", "all"):
        for cid, title, source in B_CHECKS:
            results.append(lib.CheckResult(cid, title, source, SKIP,
                                           "需 GPU/内网/远端，本机不跑；命令见 验收/README.md B 层。"))
    if args.tier in ("c", "all"):
        for cid, title, source in C_CHECKS:
            results.append(lib.CheckResult(cid, title, source, SKIP,
                                           "只能人工：签字/真人裁决/组织发函，本机无法代签。"))

    changed, missing = lib.end_snapshot(snap)
    self_audit = lib.CheckResult(
        "X.0", "工具自检：本次运行未改动被监控的交付文件", "只读硬约束",
        PASS if not changed and not missing else FAIL,
        f"监控 {len(lib.WATCHED)} 个关键文件；变化 {len(changed)} 个、丢失 {len(missing)} 个。"
        + (f"\n变化：{changed}" if changed else "")
        + (f"\n丢失：{missing}" if missing else ""),
        evidence=[lib.rel(p) for p in lib.WATCHED[:5]],
    )
    results.insert(0, self_audit)

    duration = round(time.monotonic() - started, 2)
    meta = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "duration_s": duration,
        "host": os.environ.get("COMPUTERNAME", "unknown"),
        "python": sys.version.split()[0],
        "root": str(ROOT),
        "tier": args.tier,
        "only": args.only,
    }
    counts = {k: sum(1 for r in results if r.status == k) for k in (PASS, FAIL, SKIP)}
    payload = {"meta": meta, "counts": counts, "readonly_audit": {"changed": changed, "missing": missing},
               "results": [r.to_dict() for r in results]}
    lib.write_json(RESULTS / "summary.json", payload)
    md = render_markdown(results, meta, changed, missing)
    (RESULTS / "summary.md").write_text(md, encoding="utf-8")

    print()
    print("=" * 64)
    print(f"PASS {counts[PASS]} / FAIL {counts[FAIL]} / SKIP {counts[SKIP]}  "
          f"共 {len(results)} 项，用时 {lib.fmt_secs(duration)}")
    if counts[FAIL]:
        print("FAIL：" + "，".join(r.id for r in results if r.status == FAIL))
    print(f"结果：{lib.rel(RESULTS / 'summary.md')}")
    print("=" * 64)
    return 0 if counts[FAIL] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
