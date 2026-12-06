"""Reproduce the frozen release with exactly the single adjudicated title change."""
import ast
import hashlib
import json
import shutil
from pathlib import Path
dest=Path(__file__).resolve().parent
old=dest.parent/"notice-20261204-final01"
root=old.parents[2]
src=old/"frozen"; dst=dest/"frozen"
dst.mkdir(exist_ok=False)
rows=json.loads((old/"frozen-files.json").read_text(encoding="utf8"))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
for rel,v in rows.items():
    assert sha(src/rel)==v
    (dst/rel).parent.mkdir(parents=True,exist_ok=True)
    shutil.copyfile(src/rel,dst/rel)
key="harness-v1/scenarios/validators.py"
def title_block(text):
    func=next(n for n in ast.parse(text).body if isinstance(n,ast.FunctionDef) and n.name=="_title_like")
    return "".join(text.splitlines(keepends=True)[func.lineno-1:func.end_lineno])
oldtext=(dst/key).read_text(encoding="utf8")
latest=(root/key).read_text(encoding="utf8")
before=title_block(oldtext);after=title_block(latest)
assert before!=after
with (dst/key).open("w",encoding="utf8",newline="") as handle:handle.write(oldtext.replace(before,after,1))
rows[key]=sha(dst/key)
(dest/"frozen-files.json").write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding="utf8")
shutil.copyfile(old/"freeze.py",dest/"freeze.py")
d=dest/"holdout/library-01"
d.mkdir(parents=True)
for n in ("input.json","sources.json","source.html"):shutil.copyfile(old/"holdout/library-01"/n,d/n)
print("changed source",key,"same input",sha(d/"input.json"))

