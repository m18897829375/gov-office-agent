import json,os,re,sqlite3,sys,time,subprocess,threading,hashlib
from contextlib import contextmanager
from pathlib import Path
import httpx
import routes, extended
from cell import root,run,save,now
from report import statuses
from routes import watch,route
repo=root.parents[1]
API='http://127.0.0.1:3322'
os.environ['S2_BENCH_API']=API
def fetch_partial(folder,runtime,client):
    for f in folder.glob('*/result.json'):
        result=json.loads(f.read_text('utf-8'))
        if result.get('http')!=502:continue
        msg=json.loads((f.parent/'response.json').read_text('utf8')).get('error',{}).get('message','')
        match=re.search(r'S2-[\w-]+(?=[\\/]meta\.json)',msg)
        if not match:continue
        meta_file=runtime/'dsh'/match[0]/'meta.json'
        if not meta_file.exists():continue
        meta=json.loads(meta_file.read_text('utf8'));tid=meta.get('business_task_id')
        if not tid:continue
        for suffix,label in [("","detail"),("/sessions","sessions")]:
            resp=client.get('/v1/scenarios/tasks/'+tid+suffix)
            if resp.is_success:save(f.parent/('recovered-'+label+'.json'),resp.json())
        save(f.parent/'recovered.json',dict(task_id=tid,session_id=meta.get('session_id'),meta=str(meta_file),original_http=502))
@contextmanager
def workbench(experiment):
    runtime=experiment/'runtime';home=experiment/'home'
    env={**os.environ,'GOV_DSH_HOME':str(home),'GOV_SCENARIO_RUN_ROOT':str(runtime),'PYTHONUTF8':'1'}
    subprocess.run([sys.executable,str(repo/'harness-v1/dsh/setup_home.py'),'--home',str(home)],env=env,stdout=subprocess.DEVNULL,check=True)
    with (experiment/'web.out').open('w',encoding='utf8') as out,(experiment/'web.err').open('w',encoding='utf8') as err:
        p=subprocess.Popen([sys.executable,'-u',str(repo/'harness-v1/scripts/web_server.py'),'--port','3322','--engine','dsh'],env=env,cwd=repo,stdout=out,stderr=err,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            with httpx.Client(base_url=API,headers={'Authorization':'Bearer clerk-key'},timeout=5,trust_env=False) as cli:
                for _ in range(80):
                    if p.poll() is not None:raise RuntimeError('isolated server exited '+str(p.returncode))
                    try:resp=cli.get('/v1/scenarios/meta')
                    except httpx.HTTPError:time.sleep(.25);continue
                    if resp.is_success and resp.json().get('engine',{}).get('ready') is True and resp.json()['engine'].get('dsh_home'):break
                    time.sleep(.25)
                else:raise RuntimeError('isolated API did not start')
                engine=resp.json()['engine']
                assert engine['kind']=='dsh' and engine['mock'] is False and Path(engine['dsh_home'])==home
                save(experiment/'engine.json',engine)
                routes.patch=home/'profiles/biz/cordis.patch.yml'
                yield cli,runtime
        finally:
            p.terminate();p.wait(timeout=25)
def integrity(runtime):
    journal=runtime/'journal.ndjson'
    file_rows=[json.loads(l) for l in journal.read_text('utf8').splitlines() if l] if journal.exists() else []
    with sqlite3.connect(f'file:{(runtime/"state.db").as_posix()}?mode=ro',uri=True) as db:
        table=next(t for (t,) in db.execute("select name from sqlite_master where type='table'") if 'journal' in t)
        db_rows=db.execute(f'select id,task_id,step,phase,payload_digest from "{table}" order by id').fetchall()
    file_tuples=[tuple(v[k] for k in ['id','task_id','step','phase','digest']) for v in file_rows]
    return dict(matches=file_tuples==db_rows,file_rows=len(file_tuples),sqlite_rows=len(db_rows),duplicate_file_ids=len(file_tuples)-len({t[0] for t in file_tuples}))
def isolated(phase,n,conf,split='main',offset=0,spread=0):
    name,cap,pace=conf
    label=f'iso-{phase}-{name}-{cap}-{pace}-n{n}'
    exp=root/'isolated'/label
    folder=root/'cells'/label
    if (exp/'complete.json').exists():return label
    exp.mkdir(parents=True,exist_ok=False)
    items=extended.selected(n,split,offset)
    with workbench(exp) as (cli,runtime),route(name,cap,pace) as port:
        conf_snap=httpx.get(f'http://127.0.0.1:{port}/queue/status',trust_env=False).json() if port!=6017 else {}
        save(root/(label+'.manifest.json'),dict(cell=label,n=n,runtime=str(runtime.relative_to(root)),cases=[s['case_id'] for s in items],source_lengths=[sum(len(t['text']) for t in s['input']['references']) for s in items],config=conf,route=port,split=split,offset=offset,spread_s=spread,initial_pacer=conf_snap,at=now(),timezone='Asia/Shanghai'))
        stop=threading.Event();thread=threading.Thread(target=watch,args=(root/(label+'.metrics.jsonl'),port,stop));thread.start()
        try:run(label,items,spread)
        finally:stop.set();thread.join()
        fetch_partial(folder,runtime,cli)
    check=integrity(runtime)
    save(exp/'audit-integrity.json',check)
    summary=statuses(label)
    save(exp/'complete.json',dict(**summary,integrity=check))
    print(now(),label,summary,check,flush=True)
    return label
if __name__=='__main__':
    import psutil
    old=int((root/'extended.pid').read_text(encoding='utf-8-sig'))
    if psutil.pid_exists(old):
        try:psutil.Process(old).wait()
        except psutil.NoSuchProcess:pass
    extended.job=isolated
    extended.main()


