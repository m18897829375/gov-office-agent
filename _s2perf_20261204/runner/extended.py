import datetime,itertools,json,pathlib,sys,time,psutil
import matrix as m
from cell import root,save,now
from report import statuses
def selected(n,split,rotation):
    if split=='public':return m.rows('cases-v2')[rotation:rotation+n]
    short=m.rows('controls-'+split);long=m.rows('mixed-'+split)
    group=[(long if i%2==0 else short)[i] for i in range(len(short))]
    if split=='holdout':group += [(short if i%2==0 else long)[i] for i in range(len(short))]
    return [group[(i+rotation)%len(group)] for i in range(n)]
m.load_tasks=selected
def job(phase,n,conf,split='main',offset=0,spread=0):
    name,cap,pace=conf
    label=f'{phase}-{name}-{cap if name=="fixed" else 0}-{pace if name!="direct" else 0}-n{n}'
    m.measure(name,n,cap,pace,phase,split,offset,spread)
    summary=statuses(label)
    save(root/(label+'.summary.json'),summary)
    return label
direct=('direct',0,0)
adaptive=('adaptive',16,100)
def fixed(cap,pace=100):return ('fixed',cap,pace)
def rank(label):
    s=statuses(label)
    records=[json.loads(f.read_text('utf8')) for f in (root/'cells'/label).glob('*/result.json')]
    starts=[datetime.datetime.fromisoformat(r['submitted_at']).timestamp() for r in records]
    window=max(t+r['wall_s'] for t,r in zip(starts,records))-min(starts)
    return (-s['on_time']/s['n'],(s['p95'] or 99999)/100+(s['p50'] or 99999)/200+window/300)
def main():
    pool={n:{} for n in (1,5,8,12,16,20,24)}
    for i,n in enumerate([5,20,1,8,12,16,24]):
        refs=[direct,adaptive,fixed(12)]
        for conf in refs[i%3:]+refs[:i%3]:pool[n][conf]=job('mix-base',n,conf)
    for n,caps in [(5,[2,3,4,5]),(20,[6,8,10,14,16]),(12,[6,8,10,14,16]),(16,[6,8,10,14,16])]:
        for cap in caps:pool[n][fixed(cap)]=job('mix-cap',n,fixed(cap))
    finals={}
    for n in (5,20):
        candidates=pool[n]
        def ordered():return sorted([c for c in candidates if c[0]=='fixed' and c[1]<=n],key=lambda c:rank(candidates[c]))
        if n==20 and ordered()[0][1]==16:
            for cap in [18,20]:candidates[fixed(cap)]=job('mix-extend',n,fixed(cap))
        for top in ordered()[:2]:
            for cap in [top[1]-1,top[1]+1]:
                if 1<=cap<=n and fixed(cap) not in candidates:candidates[fixed(cap)]=job('mix-finecap',n,fixed(cap))
        for c in ordered()[:2]:
            for pace in [0,50,200]:
                conf=fixed(c[1],pace);candidates[conf]=job('mix-pace',n,conf)
        finals[n]=[direct,adaptive,('fresh_adaptive',16,100),*ordered()[:2]]
        save(root/f'finalists-n{n}.json',{'configs':finals[n],'sort':[{'config':c,'score':rank(candidates[c])} for c in sorted(candidates,key=lambda c:rank(candidates[c]))]})
    for round_no in range(3):
        for n in (5,20):
            configs=finals[n];i=round_no%len(configs)
            for c in configs[i:]+configs[:i]:
                job(f'hold-r{round_no+1}',n,c,'holdout',round_no*5,.75 if round_no==1 else 0)
    for index in range(0,28,5):job(f'public-{index:02}',min(5,28-index),direct,'public',index)
    print('CORE_COMPLETE',now(),flush=True)
if __name__=='__main__':
    pid=int((root/'matrix.pid').read_text(encoding='utf-8-sig'))
    if psutil.pid_exists(pid):
        try:psutil.Process(pid).wait()
        except psutil.NoSuchProcess:pass
    main()

