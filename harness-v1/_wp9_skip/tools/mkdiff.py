import difflib, pathlib
base = pathlib.Path(r"_wp9_skip/backup")
cur  = pathlib.Path(".")
pairs = [
    (base/"eval"/"gate.py",     cur/"eval"/"gate.py"),
    (base/"tests"/"test_gate.py", cur/"tests"/"test_gate.py"),
    (base/"tests"/"test_slo.py",  cur/"tests"/"test_slo.py"),
]
out = []
for old, new in pairs:
    a = old.read_text(encoding="utf-8").splitlines(keepends=True)
    b = new.read_text(encoding="utf-8").splitlines(keepends=True)
    d = list(difflib.unified_diff(a, b, fromfile=str(old).replace("\\","/"), tofile=str(new).replace("\\","/"), n=3))
    out.extend(d)
    out.append("\n")
pathlib.Path("_wp9_skip/changes.diff").write_text("".join(out), encoding="utf-8")
print("".join(out))
