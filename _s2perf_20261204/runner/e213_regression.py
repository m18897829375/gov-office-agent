import json,pathlib,sqlite3
import extended,isolated
from cell import root,run
db_path=root.parents[1]/'harness-v1/runs/e2e/accept-20261202/accept-01/runtime/review.db'
with sqlite3.connect('file:'+db_path.as_posix()+'?mode=ro',uri=True) as db:
    material=json.loads(db.execute('select input_json from review_tasks where scenario_key=?',('S2',)).fetchone()[0])
audit_direct=('direct',0,0)
def raw(label,cases,spacing=0):return run(label,cases,spacing,assemble=False)
extended.selected=lambda n,split,offset:[{'case_id':'e213-historic-input','input':material}]
isolated.run=raw
isolated.isolated('e213-no-assembly',1,audit_direct,'historical-regression')
