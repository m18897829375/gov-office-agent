import hashlib,json,sys,shutil,difflib
from pathlib import Path
r=Path(__file__).resolve().parent
base=r.parent/'draft-readiness'
original=r.parent/'release01'
component=r.parents[1]/'runtime/submit-contention'
key='harness-v1/api/store.py'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def tree(d):return {p.relative_to(d).as_posix():sha(p) for p in d.rglob('*') if p.is_file()}
def save(p,v):p.write_text(json.dumps(v,indent=2,ensure_ascii=False),'utf8')
a=tree(base/'candidate')
assert a==json.loads((base/'sha256.json').read_bytes())
assert a[key]==sha(original/'candidate'/key)
old=(base/'candidate'/key).read_text('utf8')
new=(component/'store_after.py').read_text('utf8')
delta=''.join(difflib.unified_diff(old.splitlines(True),new.splitlines(True),'a/api/store.py','b/api/store.py'))
assert delta==(component/'candidate.diff').read_text('utf8')
assert sha(component/'store_after.py')==sys.argv[1].lower() and sha(component/'candidate.diff')==sys.argv[2].lower()
if not (r/'candidate').exists():
    shutil.copytree(base/'candidate',r/'candidate')
    shutil.copyfile(component/'store_after.py',r/'candidate'/key)
b=tree(r/'candidate')
assert a.keys()==b.keys() and {k for k in b if a[k]!=b[k]}=={key} and b[key]==sha(component/'store_after.py')
save(r/'sha256.json',b)
save(r/'seal.json',dict(files=len(b),manifest_sha256=sha(r/'sha256.json'),parent_manifest_sha256=sha(base/'sha256.json'),vs_parent=[key],sqlite_file_sha256=b[key],sqlite_patch_sha256=sha(component/'candidate.diff'),runtime_before=sha(component/'before01/result.json'),runtime_after=sha(component/'after01/result.json')))
print(sha(r/'sha256.json'))
