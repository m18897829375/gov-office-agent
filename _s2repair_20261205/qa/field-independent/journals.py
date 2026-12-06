"""Compare exact journal ordering/content with DB after a completed block; emit counts only."""
from pathlib import Path
import sqlite3,json,argparse
from contextlib import closing
def run(runtime):
 lines=[json.loads(l) for l in (runtime/"journal.ndjson").read_text(encoding="utf8").splitlines() if l]
 file=[tuple(r[n] for n in ("id","task_id","step","phase","digest")) for r in lines]
 with closing(sqlite3.connect((runtime/"state.db").resolve().as_uri()+"?mode=ro",uri=True)) as db:
  saved=db.execute("SELECT id,task_id,step,phase,payload_digest FROM journal ORDER BY id").fetchall()
 return {"rows_file":len(file),"rows_db":len(saved),"same_order_and_content":file==saved,"duplicate_file_ids":len(file)-len({r[0] for r in file}),"mismatched_positions":sum(i>=len(file) or i>=len(saved) or file[i]!=saved[i] for i in range(max(len(saved),len(file))))}
if __name__=="__main__":
 import sys
 for arg in sys.argv[1:]:
  b=json.load(open(Path(arg)/"binding.json",encoding="utf8"));r=Path(json.load(open(Path(b["prepared"])/"prepared.json",encoding="utf8"))["runtime"]);print(Path(arg).name,run(r))
