import time
from cell import root,now
from isolated import isolated
while not (root/'finish_confirm.out').exists() or 'ADDITIONAL_CONFIRMATION_COMPLETE' not in (root/'finish_confirm.out').read_text('utf8',errors='replace'):
    time.sleep(4)
for i in range(3):
    for n in (5,20):
        isolated(f'appendix12-r{i+1}',n,('fixed',12,100),'holdout',offset=i*5,spread=.75 if i==1 else 0)
print('APPENDIX12_COMPLETE',now(),flush=True)
