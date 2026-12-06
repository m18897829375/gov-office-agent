"""Launch the regular web server with its own code, profile and storage, recording imported file hashes."""
import hashlib
import json
import os
import sys
from pathlib import Path
root=Path(__file__).resolve().parent
code=root/"frozen/harness-v1"
sys.path[:0]=[str(code),str(code/"src")]
os.environ["GOV_SCENARIO_RUN_ROOT"]=str(root/"runtime")
os.environ["GOV_DSH_HOME"]=str(code/"dsh/dsh-home")
os.environ["GOV_DSH_PROFILE_NAME"]="biz"
os.environ["GOV_DSH_REPO"]=str(code)
from scripts import web_server
from scenarios import service, validators, dsh_generator
from api import scenarios, store
from scenarios import business_tools

mods=[web_server,service,validators,dsh_generator,scenarios,store,business_tools]
entries={}
for mod in mods:
    path=Path(mod.__file__).resolve()
    assert path.is_relative_to(code)
    entries[mod.__name__]={"file":str(path),"sha256":hashlib.sha256(path.read_bytes()).hexdigest()}
(root/"loaded-modules.json").write_text(json.dumps(entries,ensure_ascii=False,indent=2),encoding="utf8")
sys.exit(web_server.main(["--host","127.0.0.1","--port","3282","--engine","dsh","--dsh-profile","biz"]))
