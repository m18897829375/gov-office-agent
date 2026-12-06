import hashlib
import json
import sys
import time
from pathlib import Path
import psutil
from observe import ROOT
root=psutil.Process(int(sys.argv[1]))
recorded=set()
with (ROOT/"child-processes.jsonl").open("x",encoding="utf8",buffering=1) as stream:
    while root.is_running() and not (ROOT/"stop-monitor").exists():
        try:
            children=root.children(recursive=True)
        except psutil.Error:
            break
        for child in children:
            if child.pid in recorded: continue
            try:
                args=child.cmdline()
                files=[Path(s).resolve() for s in args if s.endswith("business_server.py") and Path(s).is_file()]
                if not files: continue
                path=files[0]
                stream.write(json.dumps({"pid":child.pid,"create_time":child.create_time(),"script":str(path),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()},ensure_ascii=False)+"\n")
                recorded.add(child.pid)
            except (psutil.Error,OSError):
                continue
        time.sleep(1)
