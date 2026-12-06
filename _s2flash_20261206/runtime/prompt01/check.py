"""Verify only S2 taskbook prose changes at the native preparation entry point."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
sys.dont_write_bytecode=True
from build import HERE,BASE,NEW,TEXT,sha,save
def render(source):
    repo=source/"harness-v1"
    sys.path[:0]=[str(repo),str(repo/"src")]
    from scenarios.dsh_generator import DSHGenerator
    out={}
    for scenario in ["S1","S2","S3"]:
        data=json.loads((repo/"scenarios/e2e/fixtures"/(scenario.lower()+"_demo.json")).read_bytes())["input"]
        for stage in ["initial","revise"]:
            previous={"content":"已有正文","validation":{"ok":False},"repair_parent_digest":"sha256:test"} if stage=="revise" else None
            prompt,_=DSHGenerator.prompt_for(None,scenario_key=scenario,input_data=data,stage=stage,
                    task_id="task-qa",revision=1 if stage=="initial" else 2,assemble=True,token="synthetic-id",
                    call_id="test:r1",previous=previous,feedback="请核对现有事实" if previous else None)
            out[scenario+":"+stage]=prompt
    return out
if __name__=="__main__":
    if len(sys.argv)>1:
        print(json.dumps(render(Path(sys.argv[1])),ensure_ascii=True))
        sys.exit()
    def read(src):
        return json.loads(subprocess.check_output([sys.executable,"-B",__file__,str(src)]))
    a=read(BASE/"candidate")
    b=read(NEW)
    cases={}
    for key,parent in a.items():
        new=b[key]
        if key.startswith("S2"):
            assert new.count(TEXT)==1 and new.replace(TEXT,"")==parent
            if key.endswith("revise"):
                assert new.index(TEXT)<new.index("本次定向修订仅写指定新版本一次")
        else:assert new==parent
        cases[key]={"added_chars":len(new)-len(parent),"sha256":hashlib.sha256(new.encode()).hexdigest()}
    assert sha(HERE/"sha256.json")==json.loads((HERE/"seal.json").read_bytes())["manifest_sha256"]
    for k,v in json.loads((HERE/"sha256.json").read_bytes()).items():assert sha(NEW/k)==v
    save(HERE/"render-checks.json",cases)
    print(json.dumps(cases))
