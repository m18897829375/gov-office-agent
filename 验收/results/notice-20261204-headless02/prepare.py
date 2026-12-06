import hashlib
import json
import shutil
from pathlib import Path
dest=Path(__file__).resolve().parent
old=dest.parent/"notice-20261204-title01"
src=old/"frozen"; dst=dest/"frozen"
dst.mkdir(exist_ok=False)
rows=json.loads((old/"frozen-files.json").read_text(encoding="utf8"))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
for rel,val in rows.items():
    assert sha(src/rel)==val
    (dst/rel).parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(src/rel,dst/rel)
key="harness-v1/dsh/dsh-home/profiles/biz/cordis.patch.yml"
p=dst/key
original=p.read_bytes()
crlf=b"\r\n" in original
data=original.decode().replace("\r\n","\n")
block="- insert:\n    - id: tool-ask-user\n      name: '@deepseek-ai/dsh-tool-ask-user'\n"
assert data.count(block)==1
edited=data.replace(block,"",1)
assert "id: gov-approval" in edited and "id: gov-pre-execute" in edited
p.write_bytes((edited.replace("\n","\r\n") if crlf else edited).encode())
rows[key]=sha(p)
template="harness-v1/dsh/profile/cordis.patch.yml"
assert (dst/template).read_bytes()==original
shutil.copyfile(p,dst/template)
rows[template]=sha(dst/template)
(dest/"frozen-files.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf8")
shutil.copyfile(old/"freeze.py",dest/"freeze.py")
d=dest/"holdout/library-01"; d.mkdir(parents=True)
for n in ("input.json","sources.json","source.html"):shutil.copyfile(old/"holdout/library-01"/n,d/n)
print("Identical profile source and installed patch:",rows[template],rows[key])

