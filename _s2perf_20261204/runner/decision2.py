import collections, datetime, itertools, json, math, os, pathlib, random, sys, time
import psutil
from isolated import isolated,root,now,save
from extended import direct,adaptive,fixed
def read(p):return json.loads(p.read_text('utf8'))
def stats(label):
    summary=read(root/'isolated'/label/'complete.json')
    recs=[read(p) for p in (root/'cells'/label).glob('*/result.json')]
    starts=[datetime.datetime.fromisoformat(r['submitted_at']).timestamp() for r in recs]
    end=max(t+r['wall_s'] for t,r in zip(starts,recs))
    return dict(audit=summary['integrity']['matches'],ready=summary['on_time']/summary['n'],visible=sum(r.get('http')==201 for r in recs)/len(recs),p50=summary['p50'],p95=summary['p95'],throughput=summary['qualified']*3600/(end-min(starts)))
def gate(s):
    return (s['audit'],s['ready'],s['visible'])
def axes(s):
    return (s['p50'] or math.inf,s['p95'] or math.inf,-s['throughput'])
def frontier(pool):
    data={c:stats(label) for c,label in pool.items()}
    best=max(gate(s) for s in data.values())
    valid=[c for c,s in data.items() if gate(s)==best]
    def dominates(a,b):
        x,y=axes(data[a]),axes(data[b])
        return all(i<=j for i,j in zip(x,y)) and any(i<j for i,j in zip(x,y))
    return [c for c in valid if not any(dominates(k,c) for k in valid)]
def ordered(p):
    return sorted(frontier(p),key=lambda c:axes(stats(p[c])))
def main():
    pool={n:{} for n in (1,5,8,12,16,20,24)}
    for i,n in enumerate([5,20,1,8,12,16,24]):
        for conf in [direct,adaptive,fixed(12)]:
            pool[n][conf]=isolated('mix-base',n,conf)
    for n,caps in [(5,[2,3,4,5]),(20,[6,8,10,14,16]),(12,[6,8,10,14,16]),(16,[6,8,10,14,16])]:
        for cap in caps:pool[n][fixed(cap)]=isolated('mix-cap',n,fixed(cap))
    finals={}
    for n in (5,20):
        allconf=pool[n]
        def fixedconf():return {c:l for c,l in allconf.items() if c[0]=='fixed' and c[1]<=n}
        if n==20 and not any(stats(l)['audit'] for l in allconf.values()):
            for cap in [4,2,1]:allconf[fixed(cap)]=isolated('mix-low',n,fixed(cap))
        coarse=fixedconf()
        if n==20 and fixed(16) in frontier(coarse):
            for cap in [18,20]:allconf[fixed(cap)]=isolated('mix-extend',n,fixed(cap))
        for top in (list(dict.fromkeys([*ordered(fixedconf()),fixed(8),fixed(14),fixed(16)])) if n==20 else ordered(fixedconf())):
            for cap in [top[1]-1,top[1]+1]:
                if 1<=cap<=n and fixed(cap) not in allconf:allconf[fixed(cap)]=isolated('mix-adj',n,fixed(cap))
        leading=list(dict.fromkeys([*ordered(fixedconf()),*([fixed(2),fixed(3),fixed(5)] if n==5 else [])]))
        for c in leading:
            for pace in [0,50,200]:
                conf=fixed(c[1],pace);allconf[conf]=isolated('mix-pace',n,conf)
        fronts=ordered(fixedconf())
        finals[n]=list(dict.fromkeys([direct,adaptive,('fresh_adaptive',16,100),*fronts,*([fixed(8),fixed(14),fixed(16)] if n==20 else [])]))
        save(root/f'finalists-iso-n{n}.json',dict(configs=finals[n],criteria='Pareto on first-verified-revision p50/p95 and physical throughput after audit-integrity, within-180s and visible yield',scores=[dict(config=c,cell=l,**stats(l)) for c,l in allconf.items()]))
    for r in range(3):
        for n in (5,20):
            configs=finals[n];i=r%len(configs)
            for c in configs[i:]+configs[:i]:
                isolated(f'hold-r{r+1}',n,c,'holdout',offset=r*5,spread=.75 if r==1 else 0)
    for i in range(0,28,5):isolated(f'public-{i:02}',min(5,28-i),direct,'public',i)
    print('ISOLATED_CORE_COMPLETE',now(),flush=True)
if __name__=='__main__':
    pid=int((root/'decision.pid').read_text(encoding='utf-8-sig'))
    if psutil.pid_exists(pid):
        try:psutil.Process(pid).wait()
        except psutil.NoSuchProcess:pass
    marker=root/'isolated/iso-mix-cap-fixed-10-100-n12'
    if (marker/'handover.txt').exists():
        assert len(list(marker.iterdir()))==1
        marker.rename(root/'isolated/checkpoint-independent-selection-no-arrivals')
    main()

