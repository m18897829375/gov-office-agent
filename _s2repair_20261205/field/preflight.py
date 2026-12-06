"""Read-only validation of snapshots, crossover ordering and unique inputs."""
from collections import Counter
from runner import HERE, frozen,read,digest
import json
def check():
    blocks,materials=frozen()
    out={}
    for v in 'ABCD':
        path=HERE.parent/'qa'/v/'sha256.json'
        manifest=read(path)
        snapshot=HERE.parent/v
        files={p.relative_to(snapshot).as_posix():digest(p) for p in snapshot.rglob('*') if p.is_file() and not {'.pytest_cache','__pycache__','.hypothesis'}.intersection(p.parts)}
        assert manifest==files,v
        out[v]={'files':len(files),'manifest':digest(path)}
    assert out['D']['manifest']=='dac35d623a5f3af0bd899b522e34468ca6adba2ac556788e127358b0fde6ab02'
    main=[w for w in blocks if w['group']=='main']
    for load in (5,20):
        for v in 'ABCD':
            cases=[c for w in main if w['version']==v and w['load']==load for c in w['cases']]
            assert len(set(cases))==len(cases)==80 and all(materials[c]['sufficient'] for c in cases)
            assert cases==[c for w in main if w['version']=='A' and w['load']==load for c in w['cases']]
        for r,order in enumerate(('ABDC','BCAD','CDBA','DACB')):
            assert ''.join(w['version'] for w in main if (w['load'],w['round'],w['wave'])==(load,r,0))==order
    counts=Counter()
    for w in blocks: counts[w['group']]+=len(w['cases'])
    assert counts=={'aa':80,'main':640,'diagnostic':160,'meeting':100,'backlog':100}
    return dict(snapshots=out,counts=counts,real_submissions=0)
if __name__=='__main__': print(json.dumps(check(),indent=2))
