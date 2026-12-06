import sqlite3
db = r'runs\e2e\e199-dsh\e199-dsh-01\runtime\state.db'
c = sqlite3.connect(db)
tabs = [r[0] for r in c.execute("select name from sqlite_master where type='table'")]
print("tables:", tabs)
for t in tabs:
    try:
        n = c.execute(f"select count(*) from {t}").fetchone()[0]
        print(t, n)
    except Exception as e:
        print(t, "ERR", e)
