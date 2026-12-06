from pathlib import Path
import hashlib,json,os,shutil,subprocess,sys
area=Path(__file__).resolve().parent
source=area.parent
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def write(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf8')
def s3_shared():
    s=source/'s3-eval'
    deps=['assert_v5.py','run_agent_eval_v4.py','run_agent_eval_v5.py','style_probe.py','score_agent_eval.py','score_agent_eval_v2.py','score_agent_eval_v3.py','score_agent_eval_v4.py','score_agent_eval_v5.py','s3-eval-set-v2.jsonl','s3-regression-set.jsonl','style-labels.jsonl']
    ids={json.loads(x)['id'] for x in (s/'s3-regression-set.jsonl').read_text('utf8').splitlines() if x.strip()}
    deps.extend(str(f.relative_to(s)) for i in ids for f in (s/'runs/agent-s3-v4'/i).glob('*') if f.name in {'trajectory.json','meta.json','output.md','structured.json'})
    out=area/'shared/s3-eval'
    hashes={}
    for rel in deps:
        dest=out/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(s/rel,dest)
        hashes[rel]=sha(dest)
        assert hashes[rel]==sha(s/rel)
    write(area/'shared/s3-fixture-sha256.json',hashes)
def shared():
    if (area/'shared/bundle-sha256.json').exists():
        raise RuntimeError('Shared inputs are already sealed')
    s3_shared()
    dep=source/'harness-v1/deploy/bundle'
    files={str(f.relative_to(dep)):sha(f) for f in dep.rglob('*') if f.is_file() and '__pycache__' not in f.parts}
    write(area/'shared/bundle-sha256.json',{'path':str(dep),'files':files})
    subprocess.run([sys.executable,'-m','pip','list','--format=json','--disable-pip-version-check'],stdout=(area/'shared/python-packages.json').open('w',encoding='utf8'),check=True)
def stage(version, previous=None):
    qa=area/'qa'/version
    v=area/version
    if previous:
        old=json.loads((area/'qa'/previous/'sha256.json').read_text('utf8'))
        current={p.relative_to(v).as_posix():sha(p) for p in v.rglob('*') if p.is_file() and not any(part in {'.pytest_cache','__pycache__','.hypothesis'} for part in p.parts)}
        manifest=qa/'sha256.json'
        if manifest.exists() and json.loads(manifest.read_text('utf8'))!=current:
            raise ValueError(f'{version} was sealed previously with different bytes')
        changed={p:{previous:old.get(p),version:current.get(p)} for p in sorted(set(current)|set(old)) if old.get(p)!=current.get(p)}
        write(qa/'changes.json',changed)
        write(qa/'sha256.json',current)
    else:
        current=json.loads((qa/'sha256.json').read_text('utf8'))
    return current
def clone(previous,version):
    if (previous,version) not in {('A','B'),('B','C'),('C','D')}: raise ValueError('Unexpected version order')
    dest=area/version
    dest.mkdir(exist_ok=False)
    for rel,d in stage(previous).items():
        out=dest/rel
        out.parent.mkdir(exist_ok=True,parents=True)
        shutil.copyfile(area/previous/rel,out)
        if sha(out)!=d: raise ValueError('Sealed version drift: '+rel)
def run(version,tag):
    qa=area/'qa'/version/tag
    qa.mkdir(parents=True,exist_ok=False)
    work=qa/'work'
    for rel,digest in stage(version).items():
        a=area/version/rel
        assert sha(a)==digest, rel
        b=work/rel
        b.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(a,b)
    shutil.copytree(area/'shared/s3-eval',work/'s3-eval')
    paths=json.loads((area/'shared/bundle-sha256.json').read_text('utf8'))
    bundle=Path(paths['path'])
    assert all(sha(bundle/k)==v for k,v in paths['files'].items()), 'shared deployment bundle drift'
    external_prefix=('GOV_','DSH_','DEEPSEEK_','OPENAI_','ANTHROPIC_','BIZ_','S2_BENCH_','AGENT_EVAL_')
    env={k:v for k,v in os.environ.items() if not k.startswith(external_prefix)}
    env.update(GOV_TEST_BUNDLE_ROOT=str(bundle),GOV_DSH_REPO=str(work/'harness-v1'),PYTHONDONTWRITEBYTECODE='1',PYTHONUTF8='1',AGENT_EVAL_ROOT=str(work/'agent-eval-v1'))
    h=work/'harness-v1'
    candidate=area/'qa'/version/'build/work/harness-v1/deploy/bundle'
    if (candidate/'tree').is_dir(): env['GOV_TEST_BUNDLE_ROOT']=str(candidate)
    # Deploy only generated settings into the disposable copy; original credentials and sessions never enter it.
    subprocess.run([sys.executable,str(h/'dsh/setup_home.py')],cwd=h,env=env,stdout=(qa/'setup-home.log').open('wb'),check=True)
    historical_manifest=json.loads((area/'shared/optional-evidence-sha256.json').read_text('utf8'))
    verify_historical=lambda: all(sha(Path(historical_manifest['base'])/k)==v for k,v in historical_manifest['files'].items())
    if not verify_historical(): raise ValueError('Optional historical evidence changed before testing')
    reference=source/'harness-v1/spike/m2-closed/evidence/a3-final-events.jsonl'
    dest=h/'spike/m2-closed/evidence'/reference.name
    dest.parent.mkdir(exist_ok=True,parents=True)
    shutil.copyfile(reference,dest)
    historical=source/'harness-v1/runs/e2e/d3-verify-lead'
    link=h/'runs/e2e'/historical.name
    link.parent.mkdir(exist_ok=True,parents=True)
    if os.name=='nt':
        import _winapi
        _winapi.CreateJunction(str(historical),str(link))
    else: link.symlink_to(historical,target_is_directory=True)
    # Fixture is read-only input to obs.ingest; the test database is always in pytest tmp_path.
    commands={'pytest':[sys.executable,'-m','pytest','-q','-ra','--tb=short','-p','no:cacheprovider','--junitxml',str(qa/'pytest.xml')],'node':['node','--test',*map(str,sorted((h/'plugins').rglob('*.test.js')))],'web-syntax':['node','--check',str(h/'web/app.js')]}
    results={}
    for label,command in commands.items():
        with (qa/(label+'.log')).open('wb') as out:
            results[label]=subprocess.run(command,cwd=h,env=env,stdout=out,stderr=subprocess.STDOUT).returncode
    if not verify_historical(): raise ValueError('Optional historical evidence changed while testing')
    write(qa/'exit-codes.json',results)
    return max(results.values())
if __name__=='__main__':
    if sys.argv[1]=='shared': shared()
    if sys.argv[1]=='clone': clone(sys.argv[2],sys.argv[3])
    if sys.argv[1]=='seal': stage(sys.argv[2],sys.argv[3])
    if sys.argv[1]=='run': sys.exit(run(sys.argv[2],sys.argv[3]))

