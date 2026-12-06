import sqlite3, json
from pathlib import Path
db = Path(r"runs/e2e/e199-dsh/e199-dsh-01/runtime/review.db")
c = sqlite3.connect(db)
tabs = [r[0] for r in c.execute("select name from sqlite_master where type='table'")]
print("tables", tabs)
for t in tabs:
    if "revision" in t:
        cols = [r[1] for r in c.execute(f"pragma table_info({t})")]
        print(t, cols)
        rows = c.execute(f"select * from {t}").fetchall()
        for r in rows:
            d = dict(zip(cols, r))
            print({k: (str(v)[:80] if v is not None else None) for k, v in d.items()})
