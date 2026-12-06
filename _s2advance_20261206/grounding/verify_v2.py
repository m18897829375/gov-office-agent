from pathlib import Path
import json,hashlib,difflib,sys
out=Path(__file__).resolve().parent
dest=out/'v2-evidence'
root=out.parents[1]
baseline=root/'_s2repair_20261205/entryfix-20261206/D-debug4'
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def dump(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf8')
base=json.loads((out/'before.json').read_bytes())
one=json.loads((out/'after.json').read_bytes())
assert all(sha(out/'candidate'/p)==v for p,v in one.items())
new={p:sha(out/'candidate2'/p) for p in base}
changed=[p for p,v in new.items() if v!=base[p]]
assert changed==['harness-v1/scenarios/s2_handoff.py']
p=changed[0]
manifest=dest/'sha256.json'
if not manifest.exists():dump(manifest,new)
assert json.loads(manifest.read_bytes())==new
assert set(new)=={x.relative_to(out/'candidate2').as_posix() for x in (out/'candidate2').rglob('*') if x.is_file()}
for name in ('candidate2-holdout','candidate2-generalization','parent-final-gate','candidate2-independent-expansion'):
    assert all(r['expected']==r['allowed'] for r in json.loads((dest/(name+'.json')).read_bytes())),name
a=json.loads((out/'after-blinded-first.json').read_bytes())
b=json.loads((dest/'candidate2-blinded-first.json').read_bytes())
assert {r['id']:r['validation']['ok'] for r in a}=={r['id']:r['validation']['ok'] for r in b}
(dest/'candidate2.diff').write_text(''.join(difflib.unified_diff((baseline/p).read_text('utf8').splitlines(True),(out/'candidate2'/p).read_text('utf8').splitlines(True),fromfile='D-debug4/'+p,tofile='candidate2/'+p)),encoding='utf8')
print('Verified',len(new),'paths. Manifest',sha(manifest),'source',new[p])
