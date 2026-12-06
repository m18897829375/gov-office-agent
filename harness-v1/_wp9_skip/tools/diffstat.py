import pathlib
text = pathlib.Path("_wp9_skip/changes.diff").read_text(encoding="utf-8").splitlines()
add = sum(1 for l in text if l.startswith("+") and not l.startswith("+++"))
rem = sum(1 for l in text if l.startswith("-") and not l.startswith("---"))
print(f"added={add} removed={rem} net={add-rem}")
for f in ("eval/gate.py","tests/test_gate.py","tests/test_slo.py"):
    pass
