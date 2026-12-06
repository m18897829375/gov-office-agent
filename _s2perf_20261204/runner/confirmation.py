import concurrent.futures,datetime,hashlib,json,sys,threading,time
from pathlib import Path
import httpx
import extended
from cell import root,run,now,save
from isolated import isolated,workbench,fetch_partial,integrity
from routes import route,watch
def read(p):return json.loads(p.read_text('utf8'))
def cache(n,conf):
    from matrix import rows
    material=rows(f'cache-{n}')
    assert len(material)==n
    original=extended.selected
    try:
        extended.selected=lambda count,split,offset:material
        for mode in ['unseen','replay']:
            isolated('cache-'+mode,n,conf,'cache-'+str(n))
    finally:extended.selected=original
def observed_active(folders):
    return sum(len(list(f.glob('*/started.json')))-len(list(f.glob('*/result.json'))) for f in folders)
def transition(conf):
    tag='continuous-'+'-'.join(map(str,conf))
    exp=root/'isolated'/tag
    if (exp/'complete.json').exists():return
    exp.mkdir(parents=True,exist_ok=False)
    names=[tag+'-low5',tag+'-add15',tag+'-recover5']
    batch=[extended.selected(5,'holdout',0),extended.selected(15,'holdout',5),extended.selected(5,'holdout',3)]
    folders=[root/'cells'/name for name in names]
    history=[]
    def event(label):history.append(dict(event=label,at=now(),external_active=observed_active(folders)))
    def wait_until(predicate,max_s):
        t=time.monotonic()
        while not predicate():
            if time.monotonic()-t>max_s:raise TimeoutError('transition wait')
            time.sleep(.1)
    with workbench(exp) as (cli,runtime),route(*conf) as port:
        save(exp/'plan.json',dict(tag=tag,config=conf,runtime=str(runtime.relative_to(root)),steps=[5,15,5],maximum_outstanding=20,description='5 concurrently; add 15 after first five starts; allow earlier requests to finish before final five'))
        for label,samples in zip(names,batch):
            save(root/(label+'.manifest.json'),dict(cell=label,cases=[s['case_id'] for s in samples],n=len(samples),runtime=str(runtime.relative_to(root)),config=conf,route=port,scenario='continuous',at=now(),timezone='Asia/Shanghai'))
        stop=threading.Event();t=threading.Thread(target=watch,args=(exp/'telemetry.jsonl',port,stop));t.start()
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as worker:
                low=worker.submit(run,names[0],batch[0]);wait_until(lambda:observed_active(folders)==5,30);event('first_five_started')
                time.sleep(5)
                high=worker.submit(run,names[1],batch[1]);wait_until(lambda:len(list(folders[1].glob('*/started.json')))==15,30);event('additional_fifteen_started')
                while not (high.done() and low.done()):
                    event('active_sample')
                    time.sleep(.4)
                low.result();high.result();event('initial_twenty_drained')
                last=worker.submit(run,names[2],batch[2]);wait_until(lambda:len(list(folders[2].glob('*/started.json')))==5,30);event('recovery_five_started')
                while not last.done():
                    event('recovery_sample');time.sleep(.4)
                last.result();event('all_clients_drained')
            if port!=6017:
                wait_until(lambda: (lambda q:q['queue_depth']==0 and q['in_flight']==0)(httpx.get(f'http://127.0.0.1:{port}/queue/status',trust_env=False).json()),15)
                event('pacer_drained')
            time.sleep(3)
            for f in folders:fetch_partial(f,runtime,cli)
        finally:stop.set();t.join();save(exp/'transition-events.json',history)
    save(exp/'complete.json',dict(config=conf,labels=names,integrity=integrity(runtime),max_external_active=max(x['external_active'] for x in history)))
if __name__=='__main__':
    action=sys.argv[1];conf=(sys.argv[2],int(sys.argv[3]),int(sys.argv[4]))
    if action=='cache':cache(int(sys.argv[5]),conf)
    elif action=='continuous':transition(conf)
    else:raise ValueError(action)
