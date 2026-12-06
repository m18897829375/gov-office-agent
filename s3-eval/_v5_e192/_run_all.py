# -*- coding: utf-8 -*-
"""E192 一键复跑：selftest → regression → mutation → rescore×2 → twocheck → mtimes。

用法（在 s3-eval/ 下）：
    python _v5_e192/_run_all.py

全部输出同时写入 `_v5_e192/run.log`。退出码 0 表示六步全绿。
"""
import hashlib
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PY = sys.executable
LOG = HERE / "run.log"


def run(argv: list) -> int:
    print(f"\n$ {' '.join(argv)}", flush=True)
    r = subprocess.run(argv, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    out = (r.stdout or "") + (r.stderr or "")
    print(out, flush=True)
    return r.returncode


def md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest()


def main() -> int:
    steps = [
        ("selftest", [PY, "score_agent_eval_v5.py", "selftest"]),
        ("regression", [PY, "score_agent_eval_v5.py", "regression"]),
        ("mutation", [PY, "score_agent_eval_v5.py", "mutation"]),
        ("score", [PY, "score_agent_eval_v5.py", "score"]),
        ("rescore_run1", [PY, "score_agent_eval_v5.py", "rescore", "--tag", "run1"]),
        ("rescore_run2", [PY, "score_agent_eval_v5.py", "rescore", "--tag", "run2"]),
        ("twocheck", [PY, "score_agent_eval_v5.py", "twocheck"]),
        ("mtimes_post", [PY, "score_agent_eval_v5.py", "mtimes", "post"]),
    ]
    (HERE / "_tworun.jsonl").unlink(missing_ok=True)
    codes, lines = {}, [f"# E192 run.log  {datetime.now().isoformat(timespec='seconds')}", ""]
    for name, argv in steps:
        code = run(argv)
        codes[name] = code
        lines.append(f"[{code}] {name}")
    lines += ["", "## 产物 md5", ""]
    for f in ("regression.txt", "mutation.txt", "rescore_v4.jsonl", "rescore_v5.jsonl",
              "compare.md", "tworun.txt", "mtimes.txt", "agent-score-v5b.jsonl",
              "agent-score-v5b-summary.json"):
        p = HERE / f
        lines.append(f"- {f}: {'缺失' if not p.exists() else md5(p)}")
    lines += ["", "## 退出码", ""] + [f"- {k}: {v}" for k, v in codes.items()]
    all_ok = all(v == 0 for v in codes.values())
    lines += ["", f"## 总判定：{'PASS' if all_ok else 'FAIL'}", ""]
    LOG.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
