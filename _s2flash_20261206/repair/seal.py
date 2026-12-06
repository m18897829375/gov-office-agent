from pathlib import Path
import hashlib,json,difflib
r=Path(__file__).resolve().parent
g=r.parents[1]/'_s2advance_20261206'
base=g/'delivery/candidate'
merged=r/'candidate'
c3=g/'grounding/post-field/candidate3'
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def files(p):
    return {q.relative_to(p).as_posix():sha(q) for q in p.rglob('*') if q.is_file()}
def save(name,obj):
    (r/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),'utf8')
baseline=files(base)
assert baseline==json.loads((g/'delivery/sha256.json').read_bytes())
manifest=files(merged)
handoff='harness-v1/scenarios/s2_handoff.py'
claims='harness-v1/scenarios/s2_claims.py'
validator='harness-v1/scenarios/validators.py'
changed={k for k in manifest if manifest[k]!=baseline.get(k)}
assert changed=={handoff,claims,validator},changed
def patch(name,paths):
    parts=[]
    for path,old,new in paths:
        before=old.read_text('utf8').splitlines(True) if old else []
        after=new.read_text('utf8').splitlines(True)
        parts.extend(difflib.unified_diff(before,after,'a/'+path if old else '/dev/null','b/'+path))
    (r/name).write_bytes(''.join(parts).encode())
patch('01-handoff-v3.diff',[(handoff,base/handoff,c3/handoff)])
patch('02-handoff-synonyms.diff',[(handoff,c3/handoff,merged/handoff)])
patch('03-claims.diff',[(claims,None,merged/claims),(validator,base/validator,merged/validator)])
save('sha256.json',manifest)
save('seal.json',dict(files=len(manifest),manifest=sha(r/'sha256.json'),baseline=sha(g/'delivery/sha256.json'),labels=sha(r/'frozen-labels-47.json'),cases=sha(r/'frozen-cases.json'),patches={p.name:sha(p) for p in sorted(r.glob('*.diff'))},changed=sorted(changed)))
