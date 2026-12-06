from pathlib import Path
import json,hashlib,difflib,xml.etree.ElementTree as xml
from collections import Counter
out=Path(__file__).resolve().parent
def read(name):return json.loads((out/name).read_bytes())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf8')
prev=out.parent/'v2-evidence/sha256.json'
assert sha(prev)=='3262b94cd07358784b918833e7c213761d36150232bbdc832f628c69fd20cc98'
base=json.loads(prev.read_bytes())
new={p:sha(out/'candidate3'/p) for p in base}
assert all(base[p]==sha(out.parent/'candidate2'/p) for p in base)
assert set(new)==set(p.relative_to(out/'candidate3').as_posix() for p in (out/'candidate3').rglob('*') if p.is_file())
changed=[p for p in base if base[p]!=new[p]]
assert changed==['harness-v1/scenarios/s2_handoff.py']
manifest=out/'sha256.json'
if not manifest.exists():save(manifest,new)
assert read('sha256.json')==new
for name in ('gate10.json','candidate3-holdout.json','candidate3-generalization.json','candidate3-independent-expansion.json','candidate3-novel.json'):
    assert all(r['allowed']==r['expected'] for r in read(name)),name
assert all(t.attrib.get('failures')=='0' and t.attrib.get('errors')=='0' and t.attrib.get('tests')=='13' for t in xml.parse(out/'routes.xml').iter('testsuite'))
ref=out.parent/'v2-evidence/candidate2-blinded-first.json'
assert [r['validation']['ok'] for r in read('candidate3-blinded-first.json')]==[r['validation']['ok'] for r in json.loads(ref.read_bytes())]
a,b,c=[read(v+'-47.json') for v in ('D-debug4','candidate2','candidate3')]
rows=[]
for x,y,z in zip(a,b,c,strict=True):
    assert x['id']==y['id']==z['id'] and x['sha256']==y['sha256']==z['sha256']
    rows.append(dict(case=z['case'],wave=z['wave'],id=z['id'],decision=z['decision'],head_sha256=z['sha256'],D_debug4=x['allowed'],candidate2=y['allowed'],candidate3=z['allowed'],offline=True))
assert len(rows)==47
assert sum(r['candidate2']!=r['candidate3'] for r in rows)==3
save(out/'transitions-47.json',rows)
p=changed[0]
(out/'candidate3.diff').write_text(''.join(difflib.unified_diff((out.parent/'candidate2'/p).read_text('utf8').splitlines(True),(out/'candidate3'/p).read_text('utf8').splitlines(True),fromfile='candidate2/'+p,tofile='candidate3/'+p)),encoding='utf8')
print('manifest',sha(manifest),'changed source',new[p])
print('novel',Counter((r['expected'],r['allowed']) for r in read('candidate3-novel.json')))
