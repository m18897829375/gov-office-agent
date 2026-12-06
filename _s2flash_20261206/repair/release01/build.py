from pathlib import Path
import json,hashlib,shutil
r=Path(__file__).resolve().parent
business=r.parent/'flash-grounding'
prompt=r.parents[1]/'runtime/prompt01'
out=r/'candidate'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def tree(d):return {p.relative_to(d).as_posix():sha(p) for p in d.rglob('*') if p.is_file()}
def read(d):return json.loads((d/'sha256.json').read_bytes())
def save(n,o):(r/n).write_text(json.dumps(o,ensure_ascii=False,indent=2),'utf8')
a,b=tree(business/'candidate'),tree(prompt/'candidate')
assert a==read(business) and b==read(prompt)
assert a.keys()==b.keys() and len(a)==681
k='harness-v1/scenarios/dsh_generator.py'
mods={'harness-v1/scenarios/s2_handoff.py','harness-v1/scenarios/s2_claims.py'}
assert {p for p in a if a[p]!=b[p]}==mods|{k}
if not out.exists():
    shutil.copytree(business/'candidate',out)
    shutil.copyfile(prompt/'candidate'/k,out/k)
m=tree(out)
assert {p for p in m if a[p]!=m[p]}=={k}
assert {p for p in m if b[p]!=m[p]}==mods
assert m[k]==b[k] and len(m)==len(a)
save('sha256.json',m)
save('seal.json',dict(files=len(m),manifest_sha256=sha(r/'sha256.json'),flash_grounding_manifest=sha(business/'sha256.json'),prompt01_manifest=sha(prompt/'sha256.json'),vs_flash_grounding=[k],vs_prompt01=sorted(mods),prompt_patch_sha256=sha(prompt/'s2-prompt.diff'),grounding_patch_sha256=sha(business/'06-flash-grounding.diff')))
