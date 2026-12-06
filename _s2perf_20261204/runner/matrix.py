import concurrent.futures,itertools,json,sys,time,threading,traceback,statistics
from routes import *
from cell import run
def rows(file):
    return [json.loads(l) for l in (root.parent/'evaldata'/(file+'.jsonl')).read_text(encoding='utf-8-sig').splitlines() if l.strip()]
def load_tasks(n,split='controls-main',offset=0):
    items=rows(split)
    return [items[(offset+i)%len(items)] for i in range(n)]
def measure(name,n,cap=12,pace=100,phase='curve',split='controls-main',offset=0,spread=0):
    label=f'{phase}-{name}-{cap if name=="fixed" else 0}-{pace if name!="direct" else 0}-n{n}'
    directory=root/'cells'/label
    if directory.is_dir():
        if len(list(directory.glob('*/result.json')))==n: return
        raise RuntimeError('incomplete previous attempt: '+label)
    selected=load_tasks(n,split,offset)
    with route(name,cap,pace) as port:
        save(root/(label+'.manifest.json'),{'cell':label,'route':str(port),'cases':[s['case_id'] for s in selected],'n':n,'spread_s':spread,'split':split,'tz':'Asia/Shanghai','at':now()})
        stop=threading.Event()
        th=threading.Thread(target=watch,args=(root/(label+'.metrics.jsonl'),port,stop))
        th.start()
        try:run(label,selected,spread)
        finally:stop.set();th.join()
    results=[json.loads(f.read_text(encoding='utf8')) for f in directory.glob('*/result.json')]
    print(now(),label,[(r.get('http'),round(r['wall_s'],1)) for r in results],flush=True)
if __name__=='__main__':
    for n in (5,20,1,8,12,16,24):
        names=['direct','adaptive','fixed']
        offset=[5,20,1,8,12,16,24].index(n)%3
        for name in names[offset:]+names[:offset]: measure(name,n)
    for n,caps in [(5,[2,3,4,5]),(12,[6,8,10,14,16]),(16,[6,8,10,14,16]),(20,[6,8,10,14,16])]:
        for cap in caps:measure('fixed',n,cap)
