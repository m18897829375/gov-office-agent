import json,sys,time,psutil
from decision import root,save,now,read,isolated,direct,adaptive,fixed,stats,frontier
def main():
    staggered={}
    for n in (5,20):
        initial=read(root/f'finalists-iso-n{n}.json')
        observed=[r for r in initial['scores'] if r['config'][0]=='fixed' and r['audit'] and r['ready']==max((i['ready'] for i in initial['scores'] if i['config'][0]=='fixed' and i['audit']),default=0)]
        caps=[3,5] if n==5 else list(dict.fromkeys([min(observed,key=lambda i:i['p50'])['config'][1],min(observed,key=lambda i:i['p95'])['config'][1]]))
        if n==20 and len(caps)==1 and caps[0]!=16:caps.append(16)
        labels={}
        for cap in caps:
            for pace in [50,0,200,100]:
                c=fixed(cap,pace)
                labels[c]=isolated('stagger',n,c,'main',0,.75)
        staggered[n]=frontier(labels)
        save(root/f'stagger-n{n}.json',{'caps':caps,'frontier':staggered[n],'scores':[dict(config=c,cell=l,**stats(l)) for c,l in labels.items()]})
    addons=root.parent/'evaldata/finalist-additions.json'
    extras=read(addons) if addons.exists() else {}
    fallback={5:[fixed(3,50),fixed(5,0)],20:[fixed(8),fixed(14),fixed(16)]}
    finals={}
    for n in (5,20):
        configs=[tuple(c) for c in read(root/f'finalists-iso-n{n}.json')['configs']]
        finals[n]=list(dict.fromkeys([*configs,*fallback[n],*staggered[n],*[tuple(c) for c in extras.get(str(n),[])]]))
    save(root/'holdout-schedule.json',dict(at=now(),configs={str(n):cs for n,cs in finals.items()},rounds=[{'index':i+1,'offset':i*5,'spread_s':.75 if i==1 else 0} for i in range(3)]))
    for i in range(3):
        for n in (5,20):
            configs=finals[n]; shift=i%len(configs)
            for c in configs[shift:]+configs[:shift]:
                isolated(f'hold-r{i+1}',n,c,'holdout',offset=i*5,spread=.75 if i==1 else 0)
    print('HOLDOUT_COMPLETE',now(),flush=True)
    for i in range(0,28,5):isolated(f'public-{i:02}',min(5,28-i),direct,'public',i)
    print('PUBLIC_SOURCE_COMPLETE',now(),flush=True)
if __name__=='__main__':
    pid=int((root/'resumed.pid').read_text(encoding='utf-8-sig'))
    if psutil.pid_exists(pid):
        try:psutil.Process(pid).wait()
        except psutil.NoSuchProcess:pass
    marker=root/'isolated/iso-hold-r1-direct-0-0-n5'
    if (marker/'handover.txt').exists():
        assert len(list(marker.iterdir()))==1
        marker.rename(root/'isolated/checkpoint-before-holdout-after-tunnel-no-arrivals')
    main()


