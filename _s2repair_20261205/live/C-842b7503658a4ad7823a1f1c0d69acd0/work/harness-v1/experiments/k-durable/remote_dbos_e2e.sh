#!/usr/bin/env bash
set -uo pipefail
BASE=/root/autodl-tmp/harness-k-durable
cd "$BASE"
./.venv/bin/python - <<'PY'
import importlib.metadata as md
print("dbos dist version:", md.version("dbos"))
import inspect
from dbos import DBOS, DBOSConfig
print("DBOSConfig:", inspect.signature(DBOSConfig.__init__) if hasattr(DBOSConfig,'__init__') else DBOSConfig)
print("DBOS attrs:", [a for a in dir(DBOS) if not a.startswith('_')][:20])
print("has workflow:", hasattr(DBOS,'workflow'), "has step:", hasattr(DBOS,'step'), "has launch:", hasattr(DBOS,'launch'))
PY

echo "=== minimal DBOS sqlite e2e ==="
rm -f "$BASE/dbos_e2e.sqlite"*
timeout 60 ./.venv/bin/python - <<'PY'
from dbos import DBOS, DBOSConfig
DBOS(config=DBOSConfig(name="kprobe", system_database_url="sqlite:////root/autodl-tmp/harness-k-durable/dbos_e2e.sqlite"))

@DBOS.step()
def step1() -> str:
    return "one"

@DBOS.step()
def step2() -> str:
    return "two"

@DBOS.workflow()
def wf() -> str:
    return step1() + "-" + step2()

DBOS.launch()
print("workflow result:", wf())
DBOS.destroy()
print("ok")
PY
