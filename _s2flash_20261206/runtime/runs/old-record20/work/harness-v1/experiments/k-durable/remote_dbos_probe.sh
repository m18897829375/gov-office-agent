#!/usr/bin/env bash
set -uo pipefail
BASE=/root/autodl-tmp/harness-k-durable
cd "$BASE"
./.venv/bin/python - <<'PY'
import inspect
from dbos import DBOSConfig
sig = inspect.signature(DBOSConfig.__init__)
print("DBOSConfig params:", list(sig.parameters)[:14])
try:
    cfg = DBOSConfig(name="k-durable", database_url="sqlite:////root/autodl-tmp/harness-k-durable/dbos.sqlite")
    print("sqlite config accepted:", cfg)
except Exception as exc:
    print("sqlite config rejected:", type(exc).__name__, exc)
PY

echo "=== DBOS sqlite support evidence ==="
./.venv/bin/python - <<'PY'
import dbos, pathlib, re
root = pathlib.Path(dbos.__file__).parent
hits = []
for p in root.rglob("*.py"):
    try:
        t = p.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        continue
    if "sqlite" in t.lower():
        hits.append((p.name, len(re.findall(r"sqlite", t, re.I))))
print("files mentioning sqlite:", hits[:8])
PY

echo "=== try minimal DBOS sqlite bootstrap ==="
timeout 40 ./.venv/bin/python - <<'PY'
import asyncio, os
os.environ.setdefault("DBOS__VMID", "local")
from dbos import DBOS, DBOSConfig
cfg = DBOSConfig(name="k-durable-probe", database_url="sqlite:////root/autodl-tmp/harness-k-durable/dbos_probe.sqlite")
try:
    DBOS(config=cfg)
    print("DBOS() constructed with sqlite OK")
except Exception as exc:
    print("DBOS(sqlite) failed:", type(exc).__name__, exc)
PY
