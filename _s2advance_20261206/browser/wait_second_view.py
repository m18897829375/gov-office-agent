from pathlib import Path
import os
import subprocess
import sys
import time

here=Path(__file__).resolve().parent
complete=here.parent/'field/live/complete.json'
while not complete.is_file():
    time.sleep(5)
for wave,suffix in [('2-candidate-5','5'),('3-candidate-20','20')]:
    subprocess.run([sys.executable,'-B','-X','utf8',str(here/'second_view.py'),'--wave',wave,'--run',sys.argv[1]+'-'+suffix],check=True)
subprocess.run([sys.executable,'-B',str(here/'timing.py')],check=True)
