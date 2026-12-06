import json, sys, tempfile
from pathlib import Path
sys.path.insert(0, "src")
from fastapi.testclient import TestClient
from gov_harness.cli import build_runtime
from api.app import create_app

root = Path("api/openapi.json")
committed = json.loads(root.read_text(encoding="utf-8"))
tmp = Path(tempfile.mkdtemp())
rt = build_runtime(tmp)
app = create_app(rt)
runtime = TestClient(app).get("/openapi.json").json()
new = [p for p in runtime["paths"] if p not in committed["paths"]]
print("new paths:", new)
for p in new:
    committed["paths"][p] = runtime["paths"][p]
# 让 components/schemas 也补齐（新端点只用到已有 schema）
for name, schema in runtime.get("components", {}).get("schemas", {}).items():
    committed.setdefault("components", {}).setdefault("schemas", {}).setdefault(name, schema)
root.write_text(json.dumps(committed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("total paths:", len(committed["paths"]))
