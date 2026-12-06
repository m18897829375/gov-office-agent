import json,hashlib,difflib
from pathlib import Path
r=Path(__file__).resolve().parent
old=r.parent/'link-fix/candidate'
new=r/'candidate'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def files(d):return {f.relative_to(d).as_posix():sha(f) for f in d.rglob('*') if f.is_file()}
def save(n,v):(r/n).write_text(json.dumps(v,ensure_ascii=False,indent=2),'utf8')
a,b=files(old),files(new)
assert a==json.loads((r.parent/'link-fix/sha256.json').read_bytes()) and a.keys()==b.keys()
changed=sorted(k for k in b if a[k]!=b[k])
assert changed==['harness-v1/scenarios/s2_claims.py','harness-v1/scenarios/s2_handoff.py']
patch=[]
for k in changed:
    patch.extend(difflib.unified_diff((old/k).read_text('utf8').splitlines(True),(new/k).read_text('utf8').splitlines(True),'a/'+k,'b/'+k))
(r/'06-flash-grounding.diff').write_bytes(''.join(patch).encode())
save('sha256.json',b)
save('seal.json',dict(files=len(b),manifest_sha256=sha(r/'sha256.json'),parent_manifest_sha256=sha(r.parent/'link-fix/sha256.json'),changed=changed,patch_sha256=sha(r/'06-flash-grounding.diff')))

