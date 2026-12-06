"""Run E234's unchanged offline QA programs against a disposable delivery copy."""
from collections import Counter
from datetime import datetime
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import _winapi

QA=Path(__file__).resolve().parent
delivery=QA.parent
project=delivery.parents[1]
old=project/'_s2repair_20261205'
entry=old/'entryfix-20261206'
sys.dont_write_bytecode=True
sys.path.insert(0,str(entry))
from formal_final import copy_checked,sha,summary,qa_bundle,qa_versions

def read(p):
    return json.loads(p.read_bytes())

def now():
    return datetime.now().astimezone().isoformat()

def run(name):
    out=QA/name
    out.mkdir(exist_ok=False)
    workspace=out/'isolated'
    workspace.mkdir()
    short_parent=Path(tempfile.mkdtemp(prefix='s2q-'))
    scratch=short_parent/'w'
    _winapi.CreateJunction(str(workspace),str(scratch))
    _winapi.CreateJunction(str(old/'shared'),str(scratch/'shared'))
    parent=entry/'qa/release-formal/D-debug4/locked-window-1'
    e234=read(parent/'results.json')
    runner_hashes={n:sha(old/n) for n in ('qa_versions.py','qa_bundle.py')}
    assert runner_hashes==e234['frozen_runner_sha256']
    for k in tuple(os.environ):
        if k.startswith(('GOV_','DSH_','BIZ_','DEEPSEEK_','OPENAI_','ANTHROPIC_','S2_BENCH_','AGENT_EVAL_','MOE_A3B_')):
            os.environ.pop(k,None)
    os.environ.update(PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',PIP_NO_INDEX='1')
    sealed=read(delivery/'sha256.json')
    assert len(sealed)==680 and sha(delivery/'sha256.json')==read(delivery/'seal.json')['manifest_sha256']
    for rel,h in sealed.items():
        copy_checked(delivery/'candidate'/rel,scratch/'D'/rel,h)
    manifest=dict(sealed)
    for rel,row in read(entry/'qa/D-debug3/historical-assets.json').items():
        assert rel not in sealed
        copy_checked(old/'D'/rel,scratch/'D'/rel,row['sha256'])
        manifest[rel]=row['sha256']
    qa_versions.area=qa_bundle.area=scratch
    qa_versions.write(scratch/'qa/D/sha256.json',manifest)
    info=dict(started=now(),delivery_files=len(sealed),delivery_manifest_sha256=sha(delivery/'sha256.json'),
              e234_reference=str(parent),runner_sha256=runner_hashes,isolated=str(workspace),short_alias=str(scratch),
              additional_frozen_fixture_files=len(manifest)-len(sealed))
    qa_versions.write(out/'start.json',info)
    bundle_exit=qa_bundle.main('D','build')
    for n in ('build.log','pytest.log','pytest.xml','exit-codes.json'):
        p=scratch/'qa/D/build'/n
        if p.exists():shutil.copyfile(p,out/('bundle-'+n))
    if bundle_exit:raise RuntimeError('Bundle build or manifest verification failed')
    formal_exit=qa_versions.run('D','formal')
    for n in ('pytest.log','pytest.xml','setup-home.log','node.log','web-syntax.log','exit-codes.json'):
        shutil.copyfile(scratch/'qa/D/formal'/n,out/n)
    status=summary(out/'pytest.xml')
    reference=summary(parent/'pytest.xml')
    diff={k:[reference.get(k),status.get(k)] for k in sorted(set(status)|set(reference)) if status.get(k)!=reference.get(k)}
    nodes=(out/'node.log').read_text('utf8',errors='replace')
    node_lines=[s for s in nodes.splitlines() if re.match(r'(?:#|ℹ) (?:tests|pass|fail|cancelled|skipped|todo) ',s)]
    paths={p.relative_to(delivery/'candidate').as_posix():sha(p) for p in (delivery/'candidate').rglob('*') if p.is_file()}
    assert paths==sealed
    failures=sorted(k for k,v in status.items() if v in ('failure','error'))
    result=dict(**info,ended=now(),bundle_exit=bundle_exit,bundle_cases=dict(Counter(summary(out/'bundle-pytest.xml').values())),
                formal_exit=formal_exit,exit_codes=read(out/'exit-codes.json'),python_status=dict(Counter(status.values())),
                failures=failures,identical_failed_nodeids=failures==sorted(e234['failures']),
                status_delta_vs_E234=diff,node_summary=node_lines,unchanged_seal=True)
    qa_versions.write(out/'result.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2),flush=True)
    assert result['identical_failed_nodeids'] and not diff and result['exit_codes']=={'pytest':1,'node':0,'web-syntax':0}
    assert any(re.search(r'pass 104$',s) for s in node_lines)
if __name__=='__main__':
    run(sys.argv[1])
