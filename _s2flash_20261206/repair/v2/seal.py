import hashlib,json,difflib
from pathlib import Path
r=Path(__file__).resolve().parent
p=Path('harness-v1/scenarios/s2_claims.py')
old=r.parent/'candidate'
new=r/'candidate'
def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def manifest(t): return {f.relative_to(t).as_posix():sha(f) for f in t.rglob('*') if f.is_file()}
def save(name,obj): (r/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),'utf8')
before=manifest(old)
after=manifest(new)
assert before==json.loads((r.parent/'sha256.json').read_bytes())
assert set(after)==set(before) and {k for k in after if before[k]!=after[k]}=={p.as_posix()}
patch=difflib.unified_diff((old/p).read_text('utf8').splitlines(True),(new/p).read_text('utf8').splitlines(True),'a/'+p.as_posix(),'b/'+p.as_posix())
(r/'04-record-scope.diff').write_bytes(''.join(patch).encode())
save('sha256.json',after)
save('seal.json',dict(files=len(after),manifest_sha256=sha(r/'sha256.json'),parent_manifest_sha256=sha(r.parent/'sha256.json'),changed=[p.as_posix()],delta_sha256=sha(r/'04-record-scope.diff'),case_sha256=sha(r/'cases.json')))
