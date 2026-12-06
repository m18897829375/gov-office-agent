import time,sys,subprocess
from cell import root,now
from confirmation import transition
from isolated import isolated
from decision import fixed
while not (root/'postcheck.out').exists() or 'CACHE_AND_CONTINUITY_COMPLETE' not in (root/'postcheck.out').read_text('utf8',errors='replace'):
    time.sleep(4)
transition(('adaptive',16,100))
subprocess.run([sys.executable,'-u',str(root/'e213_regression.py')],check=True)
print('ADDITIONAL_CONFIRMATION_COMPLETE',now(),flush=True)
