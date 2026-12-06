import ast, pathlib
cur = pathlib.Path("tests")
old = pathlib.Path("deploy/bundle/tree/harness-v1/tests")
def count(root):
    total = 0
    per = {}
    for p in root.rglob("test_*.py"):
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        n = sum(1 for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"))
        per[str(p.relative_to(root))] = n
        total += n
    return total, per
tc, pc = count(cur)
oc, po = count(old)
print("current test functions:", tc)
print("bundle snapshot test functions:", oc)
print("delta:", tc - oc)
for k in sorted(set(pc) | set(po)):
    if pc.get(k, 0) != po.get(k, 0):
        print(f"  {k}: snapshot={po.get(k,0)} now={pc.get(k,0)} delta={pc.get(k,0)-po.get(k,0)}")
