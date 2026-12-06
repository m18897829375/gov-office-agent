"""Launch the official DSH web app from the hashed snapshot; capture actual loaded module origins."""
import hashlib
import importlib
import json
import os
import sys
from pathlib import Path
run=Path(sys.argv[1]).resolve()
frozen=run/"frozen"
code=frozen/"harness-v1"
sys.path[:0]=[str(code),str(code/"src")]
os.chdir(code)
os.environ.update(GOV_DSH_REPO=str(code),GOV_DSH_HOME=str(code/"dsh/dsh-home"),GOV_DSH_SESSION_ROOT=str(run/"sessions"),DSH_CWD=str(frozen),GOV_SCENARIO_RUN_ROOT=str(run/"runtime"),PYTHONPATH=os.pathsep.join([str(code),str(code/"src")]),PYTHONDONTWRITEBYTECODE="1")
mods={}
for name in ["scripts.web_server","scenarios.dsh_generator","scenarios.validators","scenarios.service","api.scenarios","review.service","dsh.run_task"]:
    mod=importlib.import_module(name)
    source=Path(mod.__file__).resolve()
    assert source.is_relative_to(code),source
    mods[name]={"file":str(source),"sha256":hashlib.sha256(source.read_bytes()).hexdigest()}
(run/"loaded-modules.json").write_text(json.dumps(mods,ensure_ascii=False,indent=2),encoding="utf8")
from scripts.web_server import main
sys.exit(main(["--engine","dsh","--port",sys.argv[2]]))

