"""Inventory D session types, API repair claims and repeated-but-distinct persisted versions."""
import collections,json,sqlite3,sys
from pathlib import Path
from contextlib import closing
from dayaudit import read
here=Path(__file__).resolve().parent;day=here.parents[2]/"field/day-20261206-39924"
def run(snapshot):
 out=[]
 for binding in sorted((day/"live-results").glob("*/binding.json")):
  cell=binding.parent.name
  if not any("-"+v+"-" in cell for v in "CD"):continue
  rt=Path(read(Path(read(binding)["prepared"])/"prepared.json")["runtime"]);sessions=collections.defaultdict(list)
  for p in (rt/"dsh").glob("*/meta.json"):
   try:m=read(p)
   except ValueError:continue
   sessions[m.get("business_task_id")].append({"session":m.get("session_id"),"stage":m.get("stage"),"target_revision":m.get("target_revision"),"op_bound":bool(m.get("creation_operation_id"))})
  with closing(sqlite3.connect((rt/"review.db").as_uri()+"?mode=ro",uri=True)) as db:
   revs=collections.defaultdict(list)
   for task,rev,sha in db.execute("select task_id,revision,artifact_digest from revisions order by task_id,revision"):revs[task].append((rev,sha))
  with closing(sqlite3.connect((rt/"api.db").as_uri()+"?mode=ro",uri=True)) as db:claims={x[0] for x in db.execute("select distinct resource_id from api_idempotency where scope='s2-directed-revision'")}
  out.append({"cell":cell,"runtime":str(rt),"completed_sessions":sum(map(len,sessions.values())),"op_bound_sessions":sum(x["op_bound"] for ss in sessions.values() for x in ss),"revise_sessions":sum(x["stage"]=="revise" for ss in sessions.values() for x in ss),"claim_count":len(claims),"tasks_written":len(revs),"long_chain":[{"task":task,"revisions":len(rs),"unique_digests":len({sha for _,sha in rs}),"sessions":sessions[task],"claimed":task in claims} for task,rs in revs.items() if len(rs)>=10]})
 (snapshot/"implementation-path.json").write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf8")
if __name__=="__main__":run(Path(sys.argv[1]))
