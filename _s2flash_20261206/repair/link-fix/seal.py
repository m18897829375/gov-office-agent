import json,hashlib,difflib
from pathlib import Path
r=Path(__file__).resolve().parent
old=r.parent/'v2/candidate'
new=r/'candidate'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def files(d):return {f.relative_to(d).as_posix():sha(f) for f in d.rglob('*') if f.is_file()}
def save(n,v):(r/n).write_text(json.dumps(v,ensure_ascii=False,indent=2),'utf8')
a,b=files(old),files(new)
assert a==json.loads((r.parent/'v2/sha256.json').read_bytes()) and a.keys()==b.keys()
changed=sorted(k for k in b if a[k]!=b[k])
assert changed==['harness-v1/api/store.py','harness-v1/mcp/business_server.py']
patch=[]
for k in changed:
    patch.extend(difflib.unified_diff((old/k).read_text('utf8').splitlines(True),(new/k).read_text('utf8').splitlines(True),'a/'+k,'b/'+k))
(r/'05-cross-process-links.diff').write_bytes(''.join(patch).encode())
save('sha256.json',b)
save('seal.json',dict(files=len(b),manifest_sha256=sha(r/'sha256.json'),parent_manifest_sha256=sha(r.parent/'v2/sha256.json'),changed=changed,patch_sha256=sha(r/'05-cross-process-links.diff')))
