import hashlib,difflib,json,subprocess,sys
from pathlib import Path
r=Path(__file__).resolve().parent
base=r.parent/'source-combined'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def tree(p):return {f.relative_to(p).as_posix():sha(f) for f in p.rglob('*') if f.is_file()}
def save(p,v):p.write_text(json.dumps(v,indent=2,ensure_ascii=False),'utf8')
a,b=tree(base/'candidate'),tree(r/'candidate')
assert a==json.loads((base/'sha256.json').read_bytes()) and a.keys()==b.keys()
changes={'09-slot-gate':'harness-v1/scenarios/validators.py','10-record-duty':'harness-v1/scenarios/s2_claims.py','11-slot-prompt':'harness-v1/scenarios/dsh_generator.py'}
assert set(changes.values())=={k for k in a if a[k]!=b[k]}
patches={}
for factor,k in changes.items():
    diff=difflib.unified_diff((base/'candidate'/k).read_text('utf8').splitlines(True),(r/'candidate'/k).read_text('utf8').splitlines(True),'a/'+k,'b/'+k)
    path=r/(factor+'.diff')
    path.write_bytes(''.join(diff).encode())
    manifest={**a,k:b[k]}
    single=r/(factor+'-sha256.json')
    save(single,manifest)
    patches[factor]=dict(file=k,before=a[k],after=b[k],patch_sha256=sha(path),single_manifest=sha(single))
save(r/'sha256.json',b)
save(r/'seal.json',dict(files=len(b),manifest_sha256=sha(r/'sha256.json'),parent_manifest_sha256=sha(base/'sha256.json'),factors=patches))
renderer=r.parents[1]/'runtime/prompt01/check.py'
def render(t):return json.loads(subprocess.check_output([sys.executable,'-B',str(renderer),str(t/'candidate')]))
p,q=render(base),render(r)
for k in p:
    if k.startswith('S2:'):
        addition=next(line for line in q[k].splitlines(True) if line.startswith('仅为要素表的必需缺项'))
        assert len(addition)>30 and q[k].replace(addition,'')==p[k]
    else:assert q[k]==p[k]
save(r/'render-checks.json',{k:len(q[k])-len(p[k]) for k in p})
print(sha(r/'sha256.json'))
