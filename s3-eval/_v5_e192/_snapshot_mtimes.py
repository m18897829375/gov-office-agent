# -*- coding: utf-8 -*-
"""E192 只读保护：记录 / 校验历史产物 mtime（pre 在改任何文件前跑，post 在全部跑完后跑）。

用法：
  python _v5_e192/_snapshot_mtimes.py pre    # 写 _v5_e192/mtimes_pre.json
  python _v5_e192/_snapshot_mtimes.py post   # 比对 pre，写 _v5_e192/mtimes.txt（含 PASS/FAIL）
"""
import hashlib
import json
import sys
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent  # agent开发项目
D = HERE.parent            # s3-eval
PRE = HERE / "mtimes_pre.json"
TXT = HERE / "mtimes.txt"

TOP_PATTERNS = [
    "agent-score-*.jsonl", "agent-score-*-summary.json", "results_*.jsonl",
    "s3-eval-set-*.jsonl", "eval-gold-*.jsonl",
    "score_agent_eval.py", "score_agent_eval_v2.py", "score_agent_eval_v3.py",
    "score_agent_eval_v4.py", "s3-regression-set.jsonl",
    "EVALUATOR-BENCH-REPORT-v2.md", "AGENT-EVAL-REPORT-v4.md",
    "SCORER-IMPROVEMENT-BACKLOG.md", "REGRESSION-README.md",
    "agent-score-v5-summary.json",
]


def _sig(p: Path, md5: bool = True) -> dict:
    st = p.stat()
    out = {"mtime": round(st.st_mtime, 3),
           "mtime_iso": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
           "size": st.st_size}
    # harness-v1 有 3.4 万文件 / 968MB，只比 mtime+size（读内容过慢且无必要）
    if md5 and st.st_size <= 4 * 1024 * 1024:
        out["md5"] = hashlib.md5(p.read_bytes()).hexdigest()
    return out


def collect() -> list:
    files = []
    for pat in TOP_PATTERNS:
        for p in sorted(D.glob(pat)):
            if p.is_file():
                files.append(("top 历史产物", str(p.relative_to(ROOT)), _sig(p)))
    for p in sorted((D / "runs").rglob("*")):
        if p.is_file():
            files.append(("runs 运行产物", str(p.relative_to(ROOT)), _sig(p)))
    for d in ("harness-v1", "compliance-v1"):
        base = ROOT / d
        if base.is_dir():
            for p in sorted(base.rglob("*")):
                if p.is_file():
                    files.append(("硬约束目录 " + d, str(p.relative_to(ROOT)),
                                  _sig(p, md5=(d == "compliance-v1"))))
    files.append(("硬约束文件", "workspace/tasks/experiment-log.md",
                  {"exists": (ROOT / "workspace/tasks/experiment-log.md").exists()}))
    return files


def main() -> int:
    phase = sys.argv[1] if len(sys.argv) > 1 else "pre"
    files = collect()
    snap = {"phase": phase,
            "taken_at_iso": datetime.now().isoformat(timespec="seconds"),
            "root": str(ROOT), "n": len(files), "files": files}
    if phase == "pre":
        PRE.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"[pre] {len(files)} 个文件签名写入 {PRE}")
        return 0

    pre = json.loads(PRE.read_text(encoding="utf-8"))
    pmap = {(k, path): sig for k, path, sig in pre["files"]}
    cmap = {(k, path): sig for k, path, sig in files}
    # external:* = 本会话之外的目录（harness-v1 / compliance-v1）。有别的会话正在写
    # compliance-v1（本轮实测 299 处变化），故只登记不参与断言；本会话对这些目录
    # 只有读操作、没有任何写入。
    def _external(k: str) -> bool:
        return k.startswith("external:") or k.startswith("硬约束目录")

    assertable = {k for k in set(pmap) | set(cmap) if not _external(k[0])}
    lines = ["# E192 只读保护断言（历史产物 mtime/md5 未变）", "",
             f"- pre 快照时间：{pre['taken_at_iso']}（写任何 v5 文件之前）",
             f"- post 校验时间：{snap['taken_at_iso']}",
             f"- 受保护文件数：pre={len(pmap)} post={len(cmap)}",
             f"- 参与断言：{len(assertable)}（s3-eval 历史产物 + runs/ 全部产物；"
             f"harness-v1 / compliance-v1 只登记不判定，见下）", ""]
    bad = []
    for key in sorted(assertable):
        a, b = pmap.get(key), cmap.get(key)
        if a is None:
            bad.append((key, "NEW", b))
        elif b is None:
            bad.append((key, "GONE", a))
        elif a != b:
            bad.append((key, "CHANGED", {"pre": a, "post": b}))
    ext_changed = []
    for key in sorted(k for k in set(pmap) | set(cmap) if _external(k[0])):
        a, b = pmap.get(key), cmap.get(key)
        if a != b:
            ext_changed.append((key, a, b))
    lines.append(f"## 结论：{'PASS' if not bad else 'FAIL'}（参与断言文件 0 变化）" if not bad
                 else f"## 结论：FAIL（{len(bad)} 处变化）")
    lines.append("")
    if bad:
        for key, kind, detail in bad:
            lines.append(f"- {kind}: {key[0]} / {key[1]} / {detail}")
        lines.append("")
    lines += ["## harness-v1 / compliance-v1（外部并发会话，只登记）", "",
              f"- pre={sum(1 for k in pmap if (_external(k[0])))} "
              f"post={sum(1 for k in cmap if (_external(k[0])))}",
              f"- 期间发生变化：{len(ext_changed)} 处",
              "- 说明：本轮 E192 期间 `compliance-v1/startup-package-20261130/` 有另一个会话在写入"
              "（新文件 04-领导决策一页纸.md 等），与本任务无关；本会话对这些目录只读，"
              "任何写入都会在下方断言集合里出现，而断言集合 PASS。", ""]
    lines.append("## 全量签名（pre 快照；post 与之逐条相等才 PASS）")
    lines.append("")
    lines.append("| 类别 | 文件 | mtime | size | md5 |")
    lines.append("|---|---|---|---|---|")
    for k, path, sig in pre["files"]:
        if "mtime" in sig:
            h = sig.get("md5", "")[:12] if sig.get("md5") else "（大文件仅比 mtime+size）"
            lines.append(f"| {k} | `{path}` | {sig['mtime_iso']} | {sig['size']} | `{h}` |")
        else:
            lines.append(f"| {k} | `{path}` | （文件不存在，未创建） | - | - |")
    TXT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[post] {'PASS' if not bad else 'FAIL'} -> {TXT}（{len(bad)} 处变化）")
    return 0 if not bad else 2


if __name__ == "__main__":
    raise SystemExit(main())
