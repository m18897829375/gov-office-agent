#!/usr/bin/env bash
set -uo pipefail
BASE=/root/autodl-tmp/harness-k-durable
cd "$BASE"
./.venv/bin/python - <<'PY'
import importlib.metadata as m
for pkg in ("temporalio", "dbos", "sqlalchemy", "PyYAML", "jsonschema"):
    try:
        print(pkg, m.version(pkg))
    except Exception as exc:
        print(pkg, "ERR", exc)
PY
