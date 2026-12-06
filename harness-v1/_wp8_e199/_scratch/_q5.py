import sqlite3
from pathlib import Path
run = Path(r"runs/e2e/e199-dsh/e199-dsh-01")
c = sqlite3.connect(run / "runtime" / "state.db")
print("idempotency cols:", [r[1] for r in c.execute("pragma table_info(idempotency)")])
for r in c.execute("select * from idempotency"):
    print(" ", r)
print("journal:", c.execute("select kind, count(*) from journal group by kind").fetchall())
print("tool_calls:", c.execute("select tool_name, status, count(*) from tool_calls group by tool_name, status").fetchall())
