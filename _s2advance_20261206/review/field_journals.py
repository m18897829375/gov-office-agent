"""Check both hash chains and compare all ordered journal exports to SQLite."""
from pathlib import Path
from contextlib import closing
import hashlib
import json
import sqlite3
R=Path(__file__).resolve().parents[1]
def check():
    results={}
    for w in sorted((R/"field/live").glob("[1-4]-*")):
        root=w/"runtime"
        outcome={}
        for filename in ("audit.jsonl","review_audit.jsonl"):
            raw=(root/filename).read_text("utf8").splitlines()
            prev=""
            for i,line in enumerate(raw,1):
                d=json.loads(line)
                signature=d.pop("hash")
                assert d["seq"]==i and d["prev_hash"]==prev
                encoded=json.dumps(d,sort_keys=True,separators=(",",":"),ensure_ascii=False)
                assert signature=="sha256:"+hashlib.sha256((prev+"|"+encoded).encode()).hexdigest()
                prev=signature
            outcome[filename]={"n":len(raw),"last_digest":prev}
        with closing(sqlite3.connect((root/"state.db").resolve().as_uri()+"?mode=ro",uri=True)) as db:
            source=[r[0].rstrip("\n") for r in db.execute("select line from journal_event order by id")]
        lines=(root/"journal.ndjson").read_text("utf8").splitlines()
        assert lines==source
        outcome["journal_exact"]=len(lines)
        results[w.name]=outcome
    return results
if __name__=="__main__":print(json.dumps(check(),ensure_ascii=False,indent=2))
