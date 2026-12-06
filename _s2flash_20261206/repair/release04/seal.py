import hashlib,difflib,json
from pathlib import Path
r=Path(__file__).resolve().parent
old=r.parent/'release03'
def sha(f):return hashlib.sha256(f.read_bytes()).hexdigest()
def tree(d):return {p.relative_to(d).as_posix():sha(p) for p in d.rglob('*') if p.is_file()}
def save(f,x):f.write_text(json.dumps(x,ensure_ascii=False,indent=2),'utf8')
a,b=tree(old/'candidate'),tree(r/'candidate')
assert a==json.loads((old/'sha256.json').read_bytes()) and a.keys()==b.keys()
factors={'13-delimited-slots':'harness-v1/scenarios/validators.py','14-handoff-sequence':'harness-v1/scenarios/s2_handoff.py'}
assert {k for k in a if a[k]!=b[k]}==set(factors.values())
details={}
for n,k in factors.items():
    p=r/(n+'.diff'); m=r/(n+'-sha256.json')
    p.write_bytes(''.join(difflib.unified_diff((old/'candidate'/k).read_text('utf8').splitlines(True),(r/'candidate'/k).read_text('utf8').splitlines(True),'a/'+k,'b/'+k)).encode())
    save(m,{**a,k:b[k]})
    details[n]=dict(path=k,patch=sha(p),single_manifest=sha(m))
save(r/'sha256.json',b)
save(r/'seal.json',dict(files=len(b),manifest_sha256=sha(r/'sha256.json'),parent_manifest_sha256=sha(old/'sha256.json'),factors=details))
for n in ('candidate-47.json','candidate-50.json','candidate-prompt25.json','candidate-25.json','candidate-old-final25.json'):
    x,y=[json.loads((p/n).read_bytes()) for p in (old,r)]
    assert len(x)==len(y) and all(t['id']==u['id'] and t['allowed']==u['allowed'] for t,u in zip(x,y))
print(sha(r/'sha256.json'))
