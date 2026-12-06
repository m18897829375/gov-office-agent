import json, subprocess, sys, os
from pathlib import Path
sys.path.insert(0, "eval")
import gate
repo_sibling = Path(r"C:\Users\ASUS\Desktop\agent开发项目\agent-eval-v1")
bundle = gate.BUNDLE_AGENT_EVAL
out = []
out.append("# 路径事实核查（改造后执行，2026-11-30）")
out.append(f"Test-Path REPO\\agent-eval-v1 = {repo_sibling.exists()}")
out.append(f"gate.DEFAULT_DATASET = {gate.DEFAULT_DATASET}")
out.append(f"gate.DEFAULT_DATASET.is_dir() = {gate.DEFAULT_DATASET.is_dir()}")
out.append(f"gate.agent_eval_candidates() = {[str(c) for c in gate.agent_eval_candidates()]}")
report = json.loads(Path("_wp9_skip/logs/cli-fallback-out/report.json").read_text(encoding="utf-8"))
out.append(f"CLI report.json dataset.root = {report['dataset']['root']}")
out.append(f"bundle __pycache__ dirs = {len(list(bundle.rglob('__pycache__')))}")
today = Path(".").resolve()
import datetime
start = datetime.datetime.combine(datetime.date.today(), datetime.time())
changed = [p for p in bundle.rglob("*") if p.is_file() and datetime.datetime.fromtimestamp(p.stat().st_mtime) > start]
out.append(f"bundle files modified today = {len(changed)}")
out.append(f"bundle raw.jsonl lines = " + ", ".join(f"{d.name}={sum(1 for l in (d/'raw.jsonl').read_text(encoding='utf-8').splitlines() if l.strip())}" for d in (bundle/"runs").iterdir() if (d/"raw.jsonl").is_file()))
Path("_wp9_skip/logs/paths-check.txt").write_text("\n".join(out) + "\n", encoding="utf-8")
print("\n".join(out))
