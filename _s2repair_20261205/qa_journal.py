"""Cross-version black-box SQLite journal write/readback experiment; no outbox internals."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import hashlib,json,multiprocessing,os,sqlite3,sys,threading
area=Path(__file__).resolve().parent
def open_store(root):
    from gov_harness.models import SystemClock
    from gov_harness.state import StateStore
    from gov_harness.journal import SqliteJournalStore
    clock=SystemClock()
    state=StateStore(root/'state.db',clock)
    return state,SqliteJournalStore(state,root/'journal.ndjson',clock)
def worker(root,i,start):
    from gov_harness.models import JournalPhase
    name=f'task-{i:02}'
    result={'task':name,'records':[]}
    state=None
    try:
        state,j=open_store(root)
        start.wait(timeout=45)
        payload={'call_id':name,'text':'测试'}
        result['records'].append(j.record(name,1,JournalPhase.BEGIN,payload).id)
        result['records'].append(j.record(name,1,JournalPhase.COMMIT,payload).id)
    except Exception as e:
        result['error']=type(e).__name__+': '+str(e)
    finally:
        if state: state.close()
        (root/(name+'.json')).write_text(json.dumps(result,ensure_ascii=False),encoding='utf8')
def cell(base,width,mode):
    from gov_harness.models import content_digest
    root=base/f'{mode}-{width}';root.mkdir()
    s,_=open_store(root);s.close()
    if mode=='thread':
        start=threading.Barrier(width)
        with ThreadPoolExecutor(width) as ex:
            futures=[ex.submit(worker,root,i,start) for i in range(width)]
            for fut in futures:fut.result()
    else:
        ctx=multiprocessing.get_context('spawn');start=ctx.Barrier(width)
        ps=[ctx.Process(target=worker,args=(root,i,start)) for i in range(width)]
        for p in ps:p.start()
        for p in ps:p.join(55)
        for p in ps:
            if p.is_alive():p.terminate();p.join(5)
    outcomes=[json.loads(f.read_text('utf8')) for f in sorted(root.glob('task-*.json'))]
    rows=[];parse_errors=[]
    for n,line in enumerate((root/'journal.ndjson').read_bytes().splitlines(),1):
        try:
            e=json.loads(line)
            assert content_digest(e['payload'])==e['digest'],'payload digest mismatch'
            rows.append([e['id'],e['task_id'],e['step'],e['phase'],e['digest']])
        except Exception as exc:parse_errors.append([n,str(exc)])
    with sqlite3.connect(f'file:{(root/"state.db").as_posix()}?mode=ro',uri=True) as db:
        sql=list(map(list,db.execute('select id,task_id,step,phase,payload_digest from journal order by id')))
    errors=sum('error' in o for o in outcomes)+(width-len(outcomes))
    return dict(mode=mode,width=width,task_errors=errors,tasks_completed=width-errors,table_rows=len(sql),file_rows=len(rows),duplicates=len(rows)-len({r[0] for r in rows}),parse_errors=parse_errors,rows_match=sql==rows,mismatching_positions=sum(i>=len(rows) or i>=len(sql) or rows[i]!=sql[i] for i in range(max(len(rows),len(sql)))),all_expected=len(rows)==2*width and rows==sql and errors==0 and not parse_errors)
if __name__=='__main__':
    version=sys.argv[1];tag=sys.argv[2]
    h=area/version/'harness-v1/src'
    os.environ['PYTHONPATH']=str(h)
    sys.path.insert(0,str(h))
    base=area/'qa'/version/tag;base.mkdir(parents=True,exist_ok=False)
    code_files=['gov_harness/journal.py','gov_harness/state.py','gov_harness/models.py']
    source_hashes={f:hashlib.sha256((h/f).read_bytes()).hexdigest() for f in code_files}
    results=[cell(base,width,mode) for mode in ['thread','process'] for width in [5,20]]
    assert all(hashlib.sha256((h/f).read_bytes()).hexdigest()==d for f,d in source_hashes.items())
    out={'source_sha256':source_hashes,'cells':results}
    (base/'results.json').write_text(json.dumps(out,indent=2),encoding='utf8')
    print(json.dumps(results))
