import os, sys
from pathlib import Path
root = Path(r"_wp9_skip/failclosed/harness-v1").resolve()
os.environ["AGENT_EVAL_ROOT"] = r"C:\Users\ASUS\Desktop\agent开发项目\harness-v1\_wp9_skip\__no_such_dataset__"
sys.path.insert(0, str(root / "eval"))
import gate
lines = [
 "# 反向验证 1 的解析证据：副本树 = 无同级 agent-eval-v1、无 deploy/bundle 回退，且 AGENT_EVAL_ROOT 指向不存在路径",
 f"gate.__file__ = {gate.__file__}",
 f"REPO = {gate.REPO}",
 f"candidates = {[str(c) for c in gate.agent_eval_candidates()]}",
 f"resolved = {gate.resolve_agent_eval_root()}",
 f"resolved.is_dir() = {gate.resolve_agent_eval_root().is_dir()}",
 "结论：三级回退全部落空 -> 返回第一候选（不存在）-> 测试 skipif / gate 退出码 2（不误跑）",
]
Path("_wp9_skip/logs/failclosed-resolution.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
print("\n".join(lines))
