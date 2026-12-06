import sys,time,json,datetime,subprocess
from pathlib import Path
here=Path(__file__).resolve().parent
day=here.parents[2]/"field/day-20261206-39924";root=day/"live-results"
nprevious=0; seen=set()
while True:
 waves={p.parent for p in root.glob("*/*/end.json")};n=len(waves)
 if n>=nprevious+4 or (n==len(json.loads((day/"plan.json").read_text(encoding="utf8"))["blocks"]) and n!=nprevious):
  out=here/("auto-"+str(time.time_ns()))
  try:
   for script,args in [("dayaudit.py",[day,out]),("bridge.py",[out]),("fourway.py",[out]),("recoveries.py",[out])]:
    subprocess.run([sys.executable,"-X","utf8",str(here/script),*map(str,args)],check=True)
   nprevious=n
  except Exception as err:print("audit retry",str(err),flush=True)
 plans=json.loads((day/"plan.json").read_text(encoding="utf8"))
 if n==len(plans["blocks"]) or datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).hour>=22:break
 time.sleep(20)
