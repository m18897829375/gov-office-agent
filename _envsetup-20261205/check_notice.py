import os, pathlib, sqlite3

db = pathlib.Path(os.environ["LOCALAPPDATA"]) / "Codex" / "DshEvents" / "status.sqlite"
con = sqlite3.connect(str(db))
rows = con.execute(
    "SELECT source, session, turn, title, state, attempts FROM notices ORDER BY rowid DESC LIMIT 6"
).fetchall()
for r in rows:
    print(r)
print("--- our notice ---")
for r in con.execute(
    "SELECT source, session, turn, title, state, attempts FROM notices WHERE session='gpu-env-21641'"
).fetchall():
    print(r)
