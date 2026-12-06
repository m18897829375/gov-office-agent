from pathlib import Path
import difflib,hashlib,json,subprocess,sys
out=Path(__file__).resolve().parent
root=out.parents[1]
base=root/'_s2repair_20261205/entryfix-20261206/D-debug4'
def load(name):return json.loads((out/(name+'.json')).read_bytes())
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
old,new=load('before'),load('after')
assert len(old)==len(new)==680
assert sha(out/'before.json')=='146233e87dc810cc76a139219c661658a21e812e3a74076da0b530318248dd57'
assert sha(out/'after.json')=='42f479bbd620e1ed29fd15985a9f7e718ea94f3b2a51d9b3c1590eb24274e648'
for path in old:
    assert sha(base/path)==old[path] and sha(out/'candidate'/path)==new[path],path
changed=[p for p in old if old[p]!=new[p]]
assert changed==['harness-v1/scenarios/s2_handoff.py']
diff=difflib.unified_diff((base/changed[0]).read_text('utf8').splitlines(True),(out/'candidate'/changed[0]).read_text('utf8').splitlines(True),fromfile='D-debug4/'+changed[0],tofile='candidate/'+changed[0])
(out/'candidate.diff').write_text(''.join(diff),encoding='utf8')
for name in ('holdout','generalization'):
    assert all(r['expected']==r['allowed'] for r in load('after-'+name))
pre={r['id']:r for r in load('before-blinded-first')}
rows=[]
for r in load('after-blinded-first'):
    prior=pre[r['id']]
    a,b=prior['validation']['ok'],r['validation']['ok']
    if r['judgment']['decision']=='uncertain':kind='人工未定'
    else:
        want=r['judgment']['decision']=='supported'
        kind=('一致正确' if b==want else '延续原误判') if a==b else ('纠正误判' if b==want else '新退化')
    rows.append(dict(id=r['id'],case=r['case'],cell=r['cell'],ready=r['ready'],judgment=r['judgment'],before=a,after=b,result=kind))
assert sum(r['result']=='纠正误判' for r in rows if not r['ready'])==7
assert not any(r['result']=='新退化' for r in rows)
(out/'transitions.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf8')
print('680 sealed paths verified; first-body transitions verified; 72 semantic controls passed')
