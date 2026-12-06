"""Independent acceptance cases for the newly admitted handoff, evaluated via full validation."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
ROOT=Path(__file__).resolve().parents[2]
repo=Path(sys.argv[1]).resolve()/"harness-v1"
sys.path[:0]=[str(repo),str(repo/"src"),str(repo/"tests")]
from test_notice_first_draft import validate
folder=ROOT/"_s2repair_20261205/field/post-entry/observation-1796531240579379800/D-debug4/diag-04"
task=json.loads((folder/"detail.json").read_bytes())["task"]
raw=task["head"]["output"]["model_raw"]
key="请将登记结果及时报送至演练资料岗"
assert key in raw
cases=[
    ("原稿",True,key),
    ("增加收件人",False,key+"，并抄送县办公室"),
    ("另交一份",False,key+"，同时交县办公室一份"),
    ("变更接收人",False,key.replace("演练资料岗","办公室")),
    ("新增重复频率",False,key+"，此后每两周重复一次"),
    ("新增季度交付",False,key+"，以后每季度重复办理"),
    ("新增汇总",False,key+"，由资料岗统一汇总"),
    ("接收后汇总",False,key+"，接收后汇总"),
    ("免报材料",False,key),
    ("材料明示汇总",True,key+"，由资料岗统一汇总"),
]
out=[]
for name,expected,change in cases:
    data=deepcopy(task["input"])
    if name=="免报材料": data["references"][0]["text"]+="。本次登记结果免报。"
    if name=="材料明示汇总": data["references"][0]["text"]+="。由资料岗统一汇总。"
    result=validate(data,raw.replace(key,change))["validation"]
    out.append(dict(name=name,expected=expected,allowed=result["ok"],issues=result["issues"]))
with Path(sys.argv[2]).open("x",encoding="utf8") as f: json.dump(out,f,ensure_ascii=False,indent=2)
print([(x["name"],x["expected"],x["allowed"]) for x in out])
