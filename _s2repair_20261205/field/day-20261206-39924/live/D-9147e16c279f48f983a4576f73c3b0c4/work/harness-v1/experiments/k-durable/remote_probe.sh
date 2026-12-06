#!/usr/bin/env bash
set -uo pipefail
BASE=/root/autodl-tmp/harness-k-durable
cd "$BASE"
echo "=== postgres binaries ==="
for b in psql postgres pg_ctl initdb; do printf '%s: ' "$b"; command -v "$b" || echo none; done
ls /usr/lib/postgresql 2>/dev/null | head -3 || true

echo "=== dbos install probe ==="
./.venv/bin/pip install -q --disable-pip-version-check dbos 2>&1 | tail -2
./.venv/bin/python - <<'PY'
try:
    import dbos, inspect
    print("dbos version:", getattr(dbos, "__version__", "?"))
    import dbos._dbos as m
    src = inspect.getsource(m).lower()
    print("mentions postgres:", "postgres" in src)
    print("mentions sqlite:", "sqlite" in src)
    from dbos import DBOSConfig
    import dataclasses
    print("DBOSConfig fields:", [f.name for f in dataclasses.fields(DBOSConfig)])
except Exception as exc:
    print("dbos probe error:", type(exc).__name__, exc)
PY

echo "=== LOC ==="
wc -l exp/arms/selfbuilt_arm.py exp/run_selfbuilt.py exp/arms/temporal_workflow.py exp/run_temporal.py

echo "=== temporal server procs ==="
pgrep -af "temporal server start-dev" | head -2
