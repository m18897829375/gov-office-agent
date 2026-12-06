import json, sqlite3
from pathlib import Path
run = Path(r"runs/e2e/e199-dsh/e199-dsh-01")
for label in ("S2-initial-01", "S2-revise-02", "S3-initial-03"):
    m = json.load(open(run / "dsh" / label / "meta.json", encoding="utf-8"))
    print(label, "exit=", m.get("exit_code"), "timed_out=", m.get("timed_out"),
          "events=", m.get("events"), "tool_calls=", m.get("tool_calls"),
          "elapsed_s=", m.get("elapsed_s"), "session=", m.get("session_id"))
c = sqlite3.connect(run / "runtime" / "state.db")
print("\nidempotency rows:")
for r in c.execute("select key, task_id, revision from idempotency order by key"):
    print(" ", r)
print("\njournal begin/commit count:", c.execute("select kind, count(*) from journal group by kind").fetchall())
print("tool_calls:", c.execute("select tool_name, status, count(*) from tool_calls group by tool_name, status").fetchall())
