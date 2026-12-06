from isolated import isolated
from cell import root,now
import json
schedule=json.loads((root/'holdout-schedule.json').read_text('utf8'))
for r in range(3):
    for n in (5,20):
        configs=schedule['configs'][str(n)];k=r%len(configs)
        for c in configs[k:]+configs[:k]:
            phase=f'hold-r{r+1}'
            if r==2 and n==20 and c==['fixed',14,100]:phase+='-tunnel-retest'
            isolated(phase,n,tuple(c),'holdout',r*5,.75 if r==1 else 0)
print('HOLDOUT_COMPLETE',now(),flush=True)
for i in range(0,28,5):isolated(f'public-{i:02}',min(5,28-i),('direct',0,0),'public',i)
print('PUBLIC_SOURCE_COMPLETE',now(),flush=True)
with (root/'durable_verify.out').open('a',encoding='utf8') as f:f.write('PUBLIC_SOURCE_COMPLETE verified by holdout_resume2.py '+now()+'\n')
