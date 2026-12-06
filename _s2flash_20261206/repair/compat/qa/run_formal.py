"""Use E235's frozen packaging and full test runners against a disposable physical copy."""
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sys
import _winapi
import xml.etree.ElementTree as ET

QA=Path(__file__).resolve().parent
release=QA.parent
project=release.parents[2]
old=project/'_s2repair_20261205'
entry=old/'entryfix-20261206'
e235=project/'_s2advance_20261206/delivery/qa/full-02'
sys.dont_write_bytecode=True
sys.path.insert(0,str(entry))
from formal_final import copy_checked,sha,qa_bundle,qa_versions

def read(p):
    return json.loads(p.read_bytes())

def save(p,v):
    p.write_text(json.dumps(v,ensure_ascii=False,indent=2),'utf8')

def now():
    return datetime.now().astimezone().isoformat()

def xml_cases(path):
    cases={}
    for t in ET.parse(path).iter('testcase'):
        k=t.attrib['classname']+'::'+t.attrib['name']
        assert k not in cases,k
        cases[k]=next((tag for tag in ('failure','error','skipped') if t.find(tag) is not None),'pass')
    return cases

def node_cases(path):
    cases={}
    for raw in path.read_text('utf8',errors='replace').splitlines():
        m=re.match(r'^\s*([✔✖﹣]) (.*?) \([0-9.]+ms\)(?:\s.*)?$',raw)
        if m:
            assert m[2] not in cases,m[2]
            cases[m[2]]={'✔':'pass','✖':'failure','﹣':'skipped'}[m[1]]
    return cases

def delta(a,b):
    return {k:[a.get(k),b.get(k)] for k in sorted(a.keys()|b.keys()) if a.get(k)!=b.get(k)}

def preflight():
    previous=read(e235/'result.json')
    runners={n:sha(old/n) for n in ('qa_versions.py','qa_bundle.py')}
    assert runners==previous['runner_sha256']
    seal=read(release/'seal.json')
    assert sha(release/'sha256.json')==seal['manifest_sha256']
    assert seal['parent_manifest_sha256']==sha(release.with_name('release06')/'sha256.json')=='f5df53deb6f0fbf9e1ec9806617faba7c6152833e75eef806672e054f5218e3d'
    assert list(seal['changed'])==['harness-v1/scenarios/s2_claims.py','harness-v1/scenarios/s2_handoff.py']
    baseline={k:f(e235/p) for k,p,f in [('python','pytest.xml',xml_cases),('node','node.log',node_cases),('bundle','bundle-pytest.xml',xml_cases)]}
    assert all(len(baseline[k])==v for k,v in {'python':1081,'node':104,'bundle':8}.items())
    assert sorted(k for k,v in baseline['python'].items() if v=='failure')==sorted(previous['failures'])
    return runners,seal,baseline

def run(name):
    runners,seal,baseline=preflight()
    out=QA/name
    out.mkdir(exist_ok=False)
    scratch=out/'isolated'
    scratch.mkdir()
    assert scratch.resolve()==scratch and scratch.is_relative_to(QA)
    _winapi.CreateJunction(str(old/'shared'),str(scratch/'shared'))
    for k in tuple(os.environ):
        if k.startswith(('GOV_','DSH_','BIZ_','DEEPSEEK_','OPENAI_','ANTHROPIC_','S2_BENCH_','AGENT_EVAL_','MOE_A3B_')):
            os.environ.pop(k,None)
    os.environ.update(PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',PIP_NO_INDEX='1')
    sealed=read(release/'sha256.json')
    assert len(sealed)==681
    for rel,digest in sealed.items():
        copy_checked(release/'candidate'/rel,scratch/'D'/rel,digest)
    manifest=dict(sealed)
    for rel,row in read(entry/'qa/D-debug3/historical-assets.json').items():
        assert rel not in sealed
        copy_checked(old/'D'/rel,scratch/'D'/rel,row['sha256'])
        manifest[rel]=row['sha256']
    qa_versions.area=qa_bundle.area=scratch
    qa_versions.write(scratch/'qa/D/sha256.json',manifest)
    info=dict(started=now(),source_manifest=seal['manifest_sha256'],source_files=len(sealed),
              additional_frozen_assets=len(manifest)-len(sealed),frozen_runner_sha256=runners,
              isolated=str(scratch),e235_reference=str(e235))
    save(out/'start.json',info)
    bundle_exit=qa_bundle.main('D','build')
    for n in ('build.log','pytest.log','pytest.xml','exit-codes.json'):
        p=scratch/'qa/D/build'/n
        if p.exists():shutil.copyfile(p,out/('bundle-'+n))
    if bundle_exit:raise RuntimeError('Offline bundle failed; see '+str(out))
    formal_exit=qa_versions.run('D','formal')
    for n in ('pytest.log','pytest.xml','setup-home.log','node.log','web-syntax.log','exit-codes.json'):
        shutil.copyfile(scratch/'qa/D/formal'/n,out/n)
    current={'python':xml_cases(out/'pytest.xml'),'node':node_cases(out/'node.log'),'bundle':xml_cases(out/'bundle-pytest.xml')}
    diffs={k:delta(baseline[k],current[k]) for k in baseline}
    failed={k:v for k,v in current['python'].items() if v!='pass'}
    counts={k:dict(Counter(items.values())) for k,items in current.items()}
    for k in baseline:
        save(out/(k+'-cases.json'),current[k])
    paths={p.relative_to(release/'candidate').as_posix():sha(p) for p in (release/'candidate').rglob('*') if p.is_file()}
    assert paths==sealed
    result=dict(**info,ended=now(),bundle_exit=bundle_exit,formal_exit=formal_exit,exit_codes=read(out/'exit-codes.json'),
                totals=counts,status_delta_vs_E235=diffs,failed_python_cases=failed,unchanged_seal=True)
    save(out/'result.json',result)
    print(json.dumps({'counts':counts,'deltas':diffs,'exit_codes':result['exit_codes']},ensure_ascii=False))
    return int(any(diffs.values()) or result['exit_codes']!={'pytest':1,'node':0,'web-syntax':0})
if __name__=='__main__':
    if sys.argv[1]=='--preflight':
        runners,seal,baseline=preflight()
        print({k:dict(Counter(v.values())) for k,v in baseline.items()})
    else:
        sys.exit(run(sys.argv[1]))

