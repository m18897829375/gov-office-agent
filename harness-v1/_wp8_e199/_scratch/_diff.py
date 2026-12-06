import difflib
from pathlib import Path
pairs = [
    ("api/scenarios.py", "_wp8_e199/backup/api_scenarios.py.20261130-200309.bak"),
    ("scenarios/service.py", "_wp8_e199/backup/scenarios_service.py.20261130-200309.bak"),
    ("mcp/business_server.py", "_wp8_e199/backup/mcp_business_server.py.20261130-200309.bak"),
    ("dsh/run_task.py", "_wp8_e199/backup/dsh_run_task.py.20261130-200309.bak"),
]
lines = []
for cur, bak in pairs:
    a = Path(bak).read_text(encoding="utf-8").splitlines()
    b = Path(cur).read_text(encoding="utf-8").splitlines()
    diff = list(difflib.unified_diff(a, b, fromfile=bak, tofile=cur, lineterm="", n=2))
    lines.append(f"### {cur}  (mtime {Path(cur).stat().st_mtime_ns})  +{sum(1 for d in diff if d.startswith('+') and not d.startswith('+++'))}/-{sum(1 for d in diff if d.startswith('-') and not d.startswith('---'))}")
    lines.extend(diff)
Path("_wp8_e199/patch.diff").write_text("\n".join(lines), encoding="utf-8")
print("\n".join(lines))
